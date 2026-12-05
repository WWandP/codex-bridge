"""SQLite + FTS5 + digests storage and search."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from .config import SCHEMA_VERSION, Settings, build_synonyms
from .formatting import format_local_ts, is_under_root, latest_iso_ts
from .parser import parse_file_for_index


class SessionStore:
    """Manages incremental SQLite indexing, digests, facets, and FTS5 search."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._schema_verified = False
        self._index_cache: Optional[Tuple[int, int, Dict[str, Dict[str, Any]]]] = None
        self._synonyms_cache: Optional[Tuple[Optional[Tuple[int, int]], Dict[str, List[str]]]] = None

    def open_db(self) -> sqlite3.Connection:
        """Open (and initialize/migrate if needed) the local SQLite database."""
        db_existed = self.settings.db_path.is_file()
        if not db_existed:
            self._schema_verified = False
        self.settings.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.settings.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        if self._schema_verified and db_existed:
            return conn
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS session_digests (
                session_id TEXT PRIMARY KEY,
                turn_count_at_digest INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL,
                key_decisions TEXT NOT NULL DEFAULT '',
                modified_files TEXT NOT NULL DEFAULT '',
                pitfalls TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'done',
                generator TEXT NOT NULL DEFAULT 'gemini',
                updated_at TEXT NOT NULL
            );
            """
        )

        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if row is None or row["value"] != SCHEMA_VERSION:
            conn.executescript(
                """
                DROP TABLE IF EXISTS session_embeddings;
                DROP TABLE IF EXISTS sessions_fts;
                DROP TABLE IF EXISTS sessions;
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    file_path TEXT UNIQUE NOT NULL,
                    mtime REAL NOT NULL,
                    size INTEGER NOT NULL,
                    thread_name TEXT NOT NULL DEFAULT '',
                    cwd TEXT NOT NULL DEFAULT '',
                    git_root TEXT NOT NULL DEFAULT '',
                    repos_json TEXT NOT NULL DEFAULT '[]',
                    hosts_json TEXT NOT NULL DEFAULT '[]',
                    branches_json TEXT NOT NULL DEFAULT '[]',
                    timestamp TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    first_user_message TEXT NOT NULL DEFAULT '',
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    is_archived INTEGER NOT NULL DEFAULT 0,
                    searchable_text TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX idx_sessions_updated ON sessions(updated_at DESC, mtime DESC);
                CREATE INDEX idx_sessions_cwd ON sessions(cwd);
                CREATE VIRTUAL TABLE sessions_fts USING fts5(
                    session_id UNINDEXED,
                    thread_name,
                    cwd,
                    repos_json,
                    hosts_json,
                    branches_json,
                    searchable_text,
                    tokenize='trigram'
                );
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            conn.commit()
        self._schema_verified = True
        return conn

    def _get_synonyms(self) -> Dict[str, List[str]]:
        syn_path = self.settings.synonyms_file
        try:
            st = syn_path.stat()
            sig: Optional[Tuple[int, int]] = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if self._synonyms_cache is not None and self._synonyms_cache[0] == sig:
            return self._synonyms_cache[1]
        mapping = build_synonyms(syn_path)
        self._synonyms_cache = (sig, mapping)
        return mapping

    def _load_session_index(self) -> Dict[str, Dict[str, Any]]:
        index_path = self.settings.codex_home / "session_index.jsonl"
        try:
            st = index_path.stat()
        except OSError:
            self._index_cache = None
            return {}
        if (
            self._index_cache is not None
            and self._index_cache[0] == st.st_mtime_ns
            and self._index_cache[1] == st.st_size
        ):
            return self._index_cache[2]

        index: Dict[str, Dict[str, Any]] = {}
        try:
            with index_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    sid = rec.get("id")
                    if isinstance(sid, str) and sid:
                        index[sid] = rec
        except OSError:
            return {}
        self._index_cache = (st.st_mtime_ns, st.st_size, index)
        return index

    def _iter_session_files(self) -> List[Tuple[Path, bool, float, int]]:
        files: List[Tuple[Path, bool, float, int]] = []

        def _scan(root: Path, is_arch: bool, recursive: bool) -> None:
            stack = [root]
            while stack:
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            if recursive and entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.name.endswith(".jsonl") and entry.is_file(follow_symlinks=False):
                                try:
                                    st = entry.stat(follow_symlinks=False)
                                    files.append((Path(entry.path), is_arch, st.st_mtime, st.st_size))
                                except OSError:
                                    continue
                except OSError:
                    continue

        sessions_dir = self.settings.codex_home / "sessions"
        if sessions_dir.is_dir():
            _scan(sessions_dir, False, True)
        archived_dir = self.settings.codex_home / "archived_sessions"
        if archived_dir.is_dir():
            _scan(archived_dir, True, False)
        return files

    def sync_index(self, conn: sqlite3.Connection) -> None:
        """Incrementally synchronize SQLite tables with Codex JSONL files on disk."""
        index = self._load_session_index()
        disk_by_path: Dict[str, Tuple[Path, bool, float, int]] = {
            str(p): (p, is_arch, mtime, size)
            for p, is_arch, mtime, size in self._iter_session_files()
        }

        existing = {
            r["file_path"]: r
            for r in conn.execute(
                "SELECT session_id, file_path, mtime, size, thread_name, updated_at, is_archived FROM sessions"
            ).fetchall()
        }
        deleted = [fp for fp in existing if fp not in disk_by_path]
        to_upsert: List[Dict[str, Any]] = []
        meta_updates: List[Tuple[str, str, int, str]] = []

        for fp, (p, is_arch, mtime, size) in disk_by_path.items():
            row = existing.get(fp)
            if row is None or row["mtime"] != mtime or row["size"] != size:
                to_upsert.append(parse_file_for_index(p, is_arch, index, self.settings.codex_home))
                continue
            sid = row["session_id"]
            entry = index.get(sid, {})
            new_name = (entry.get("thread_name") or "") if entry else row["thread_name"]
            idx_updated = (entry.get("updated_at") or "") if entry else ""
            new_updated = latest_iso_ts(row["updated_at"], idx_updated)
            new_arch = 1 if is_arch else 0
            if new_name != row["thread_name"] or new_updated != row["updated_at"] or new_arch != row["is_archived"]:
                meta_updates.append((new_name, new_updated, new_arch, sid))

        if not deleted and not to_upsert and not meta_updates:
            return

        with conn:
            for fp in deleted:
                sid = existing[fp]["session_id"]
                conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (sid,))
                conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))

            for m in to_upsert:
                repos_j = json.dumps(m["repos"], ensure_ascii=False)
                hosts_j = json.dumps(m["hosts"], ensure_ascii=False)
                branches_j = json.dumps(m["branches"], ensure_ascii=False)
                conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (m["session_id"],))
                conn.execute(
                    """
                    INSERT INTO sessions (
                        session_id, file_path, mtime, size, thread_name, cwd,
                        git_root, repos_json, hosts_json, branches_json,
                        timestamp, updated_at, source, model, first_user_message,
                        turn_count, is_archived, searchable_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        file_path=excluded.file_path, mtime=excluded.mtime, size=excluded.size,
                        thread_name=excluded.thread_name, cwd=excluded.cwd, git_root=excluded.git_root,
                        repos_json=excluded.repos_json, hosts_json=excluded.hosts_json,
                        branches_json=excluded.branches_json, timestamp=excluded.timestamp,
                        updated_at=excluded.updated_at, source=excluded.source, model=excluded.model,
                        first_user_message=excluded.first_user_message, turn_count=excluded.turn_count,
                        is_archived=excluded.is_archived, searchable_text=excluded.searchable_text
                    """,
                    (
                        m["session_id"], m["file_path"], m["mtime"], m["size"], m["thread_name"], m["cwd"],
                        m["git_root"], repos_j, hosts_j, branches_j, m["timestamp"], m["updated_at"],
                        m["source"], m["model"], m["first_user_message"], m["turn_count"], m["is_archived"],
                        m["searchable_text"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO sessions_fts (
                        session_id, thread_name, cwd, repos_json, hosts_json, branches_json, searchable_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (m["session_id"], m["thread_name"], m["cwd"], repos_j, hosts_j, branches_j, m["searchable_text"]),
                )

            for new_name, new_updated, new_arch, sid in meta_updates:
                conn.execute(
                    "UPDATE sessions SET thread_name = ?, updated_at = ?, is_archived = ? WHERE session_id = ?",
                    (new_name, new_updated, new_arch, sid),
                )
                conn.execute("UPDATE sessions_fts SET thread_name = ? WHERE session_id = ?", (new_name, sid))

    @staticmethod
    def apply_common_filters(
        where_clauses: List[str],
        params: List[Any],
        cwd_filter: str = "",
        repo_filter: str = "",
        host_filter: str = "",
        days: Optional[Any] = None,
        prefix: str = "",
    ) -> None:
        p = f"{prefix}." if prefix else ""
        if cwd_filter:
            where_clauses.append(f"LOWER({p}cwd) LIKE ?")
            params.append(f"%{cwd_filter.lower()}%")
        if repo_filter:
            where_clauses.append(f"(LOWER({p}repos_json) LIKE ? OR LOWER({p}git_root) LIKE ?)")
            rf = f"%{repo_filter.lower()}%"
            params.extend([rf, rf])
        if host_filter:
            where_clauses.append(f"LOWER({p}hosts_json) LIKE ?")
            params.append(f"%{host_filter.lower()}%")
        if days is not None:
            cutoff = dt.datetime.now(dt.timezone.utc).timestamp() - (float(days) * 86400.0)
            where_clauses.append(f"{p}mtime >= ?")
            params.append(cutoff)

    def resolve_session_meta(self, session_id: str, include_digest: bool = False) -> Optional[Dict[str, Any]]:
        """Sync index and resolve 'latest', exact UUID, or unique UUID prefix."""
        conn = self.open_db()
        try:
            self.sync_index(conn)
            if session_id.lower() in ("", "latest"):
                row = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC, mtime DESC LIMIT 1").fetchone()
                if row is None:
                    return None
            else:
                row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
                if row is None:
                    matches = conn.execute(
                        "SELECT * FROM sessions WHERE session_id LIKE ? ORDER BY updated_at DESC LIMIT 6",
                        (f"{session_id}%",),
                    ).fetchall()
                    if len(matches) == 1:
                        row = matches[0]
                    elif len(matches) > 1:
                        ids = ", ".join(m["session_id"] for m in matches[:5])
                        raise ValueError(f"Ambiguous session_id prefix `{session_id}`: matches {ids}")
                    else:
                        raise ValueError(f"Session `{session_id}` not found.")
            meta = dict(row)
            if include_digest:
                d_row = conn.execute(
                    "SELECT * FROM session_digests WHERE session_id = ?", (meta["session_id"],)
                ).fetchone()
                meta["_saved_digest"] = dict(d_row) if d_row is not None else None
        finally:
            conn.close()

        fp = Path(meta["file_path"])
        if not is_under_root(fp, self.settings.codex_home):
            raise ValueError(f"Session file path `{fp}` is outside CODEX_HOME `{self.settings.codex_home}`.")
        return meta

    def load_saved_digest(self, session_id: str) -> Optional[Dict[str, Any]]:
        if not self.settings.db_path.is_file():
            return None
        conn = self.open_db()
        try:
            row = conn.execute("SELECT * FROM session_digests WHERE session_id = ?", (session_id,)).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def _fts_query_rows(
        self,
        conn: sqlite3.Connection,
        term_groups: List[List[str]],
        cwd_filter: str,
        repo_filter: str,
        host_filter: str,
        days: Optional[Any],
        limit: int,
    ) -> List[sqlite3.Row]:
        where_clauses: List[str] = []
        params: List[Any] = []
        use_fts = False
        fts_parts: List[str] = []

        for grp in term_groups:
            long_alts = [t for t in grp if len(t) >= 3]
            if len(long_alts) == len(grp) and long_alts:
                use_fts = True
                quoted = ['"' + t.replace('"', '""') + '"' for t in long_alts]
                fts_parts.append(quoted[0] if len(quoted) == 1 else "(" + " OR ".join(quoted) + ")")
            else:
                hay_expr = (
                    "LOWER(sessions.thread_name || '\n' || sessions.cwd || '\n' || "
                    "sessions.repos_json || '\n' || sessions.hosts_json || '\n' || "
                    "sessions.branches_json || '\n' || sessions.searchable_text)"
                )
                where_clauses.append("(" + " OR ".join(f"INSTR({hay_expr}, ?) > 0" for _ in grp) + ")")
                params.extend(grp)

        join_sql = ""
        if use_fts and fts_parts:
            join_sql = "JOIN sessions_fts ON sessions.session_id = sessions_fts.session_id"
            where_clauses.insert(0, "sessions_fts MATCH ?")
            params.insert(0, " ".join(fts_parts))

        self.apply_common_filters(where_clauses, params, cwd_filter, repo_filter, host_filter, days, prefix="sessions")
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        sql = (
            f"SELECT sessions.session_id, sessions.thread_name, sessions.cwd, sessions.repos_json, "
            f"sessions.hosts_json, sessions.updated_at, sessions.first_user_message, "
            f"sessions.turn_count, sessions.searchable_text "
            f"FROM sessions {join_sql} {where_sql} "
            f"ORDER BY sessions.updated_at DESC, sessions.mtime DESC LIMIT ?"
        )
        return conn.execute(sql, [*params, limit]).fetchall()

    def search_hybrid(
        self,
        query: str,
        limit: int = 10,
        cwd_filter: str = "",
        repo_filter: str = "",
        host_filter: str = "",
        days: Optional[Any] = None,
        expand_synonyms: bool = True,
    ) -> Tuple[List[Tuple[sqlite3.Row, str]], List[str]]:
        """Run SQLite FTS5 + domain synonym expansion search."""
        terms = [t.lower() for t in query.split() if t.strip()]
        synonyms = self._get_synonyms() if expand_synonyms else {}
        exact_groups = [[t] for t in terms]
        expanded_groups = [
            [t, *(s for s in synonyms.get(t, []) if s != t)] for t in terms
        ]

        conn = self.open_db()
        try:
            self.sync_index(conn)
            exact_rows = self._fts_query_rows(conn, exact_groups, cwd_filter, repo_filter, host_filter, days, limit * 2)
            syn_rows = (
                self._fts_query_rows(conn, expanded_groups, cwd_filter, repo_filter, host_filter, days, limit * 2)
                if expand_synonyms and expanded_groups != exact_groups and len(exact_rows) < limit
                else []
            )
        finally:
            conn.close()

        rrf: Dict[str, float] = {}
        row_map: Dict[str, sqlite3.Row] = {}
        sources: Dict[str, List[str]] = {}

        for rank, r in enumerate(exact_rows, 1):
            sid = r["session_id"]
            row_map[sid] = r
            rrf[sid] = rrf.get(sid, 0.0) + 1.5 / (60.0 + rank)
            sources.setdefault(sid, []).append("fts")
        for rank, r in enumerate(syn_rows, 1):
            sid = r["session_id"]
            row_map[sid] = r
            if "fts" not in sources.get(sid, []):
                rrf[sid] = rrf.get(sid, 0.0) + 0.9 / (60.0 + rank)
                sources.setdefault(sid, []).append("syn")

        ranked_sids = sorted(row_map.keys(), key=lambda s: -rrf[s])[:limit]
        highlight_terms = list({t for grp in expanded_groups for t in grp})
        return [(row_map[sid], "+".join(sources.get(sid, ["fts"]))) for sid in ranked_sids], highlight_terms

    def list_sessions(
        self,
        limit: int = 20,
        cwd_filter: str = "",
        repo_filter: str = "",
        host_filter: str = "",
        days: Optional[Any] = None,
        include_archived: bool = True,
    ) -> List[sqlite3.Row]:
        where_clauses: List[str] = []
        params: List[Any] = []
        if not include_archived:
            where_clauses.append("is_archived = 0")
        self.apply_common_filters(where_clauses, params, cwd_filter, repo_filter, host_filter, days)
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        sql = (
            f"SELECT session_id, thread_name, cwd, repos_json, hosts_json, updated_at, model, first_user_message, turn_count "
            f"FROM sessions {where_sql} ORDER BY updated_at DESC, mtime DESC LIMIT ?"
        )
        conn = self.open_db()
        try:
            self.sync_index(conn)
            return conn.execute(sql, [*params, limit]).fetchall()
        finally:
            conn.close()

    def save_digest(
        self,
        session_id: str,
        summary: str,
        title: str = "",
        key_decisions: str = "",
        modified_files: str = "",
        pitfalls: str = "",
        status: str = "done",
        generator: str = "gemini",
    ) -> Tuple[str, str, int]:
        meta = self.resolve_session_meta(session_id)
        if meta is None:
            raise ValueError(f"No Codex sessions found under `{self.settings.codex_home}`.")
        sid = meta["session_id"]
        final_title = title.strip() or meta.get("thread_name") or meta.get("first_user_message") or sid
        turns = int(meta.get("turn_count") or 0)
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

        conn = self.open_db()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO session_digests (
                        session_id, turn_count_at_digest, title, summary,
                        key_decisions, modified_files, pitfalls, status, generator, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        turn_count_at_digest=excluded.turn_count_at_digest, title=excluded.title,
                        summary=excluded.summary, key_decisions=excluded.key_decisions,
                        modified_files=excluded.modified_files, pitfalls=excluded.pitfalls,
                        status=excluded.status, generator=excluded.generator, updated_at=excluded.updated_at
                    """,
                    (sid, turns, final_title, summary, key_decisions, modified_files, pitfalls, status, generator, now_iso),
                )
        finally:
            conn.close()
        return sid, final_title, turns

    def get_digests(
        self,
        days: Optional[Any] = None,
        repo_filter: str = "",
        host_filter: str = "",
        cwd_filter: str = "",
        only_missing: bool = False,
        limit: int = 30,
    ) -> List[sqlite3.Row]:
        where_clauses: List[str] = []
        params: List[Any] = []
        self.apply_common_filters(where_clauses, params, cwd_filter, repo_filter, host_filter, days, prefix="s")
        conn = self.open_db()
        try:
            self.sync_index(conn)
            if only_missing:
                where_clauses.append("(d.session_id IS NULL OR d.turn_count_at_digest < s.turn_count)")
                where_sql = "WHERE " + " AND ".join(where_clauses)
                return conn.execute(
                    f"""
                    SELECT s.session_id, s.updated_at, s.turn_count, s.repos_json, s.hosts_json,
                           s.thread_name, s.first_user_message, COALESCE(d.turn_count_at_digest, 0) AS digest_turns
                    FROM sessions s
                    LEFT JOIN session_digests d ON s.session_id = d.session_id
                    {where_sql}
                    ORDER BY s.updated_at DESC, s.mtime DESC LIMIT ?
                    """,
                    [*params, limit],
                ).fetchall()

            where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
            return conn.execute(
                f"""
                SELECT d.*, s.updated_at AS session_updated_at, s.turn_count AS current_turns,
                       s.cwd, s.repos_json, s.hosts_json
                FROM session_digests d
                JOIN sessions s ON d.session_id = s.session_id
                {where_sql}
                ORDER BY s.updated_at DESC, s.mtime DESC LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        finally:
            conn.close()

    def collect_facets(self, days: Optional[Any] = None) -> Dict[str, Any]:
        where_clauses: List[str] = []
        params: List[Any] = []
        self.apply_common_filters(where_clauses, params, days=days)
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        conn = self.open_db()
        try:
            self.sync_index(conn)
            rows = conn.execute(
                f"SELECT session_id, cwd, repos_json, hosts_json, branches_json, model, updated_at "
                f"FROM sessions {where_sql}",
                params,
            ).fetchall()
            if where_clauses:
                where_s_clauses: List[str] = []
                params_s: List[Any] = []
                self.apply_common_filters(where_s_clauses, params_s, days=days, prefix="s")
                and_s = " AND " + " AND ".join(where_s_clauses)
            else:
                params_s, and_s = [], ""
            digest_count = conn.execute(
                "SELECT COUNT(*) FROM session_digests d JOIN sessions s ON d.session_id = s.session_id "
                f"WHERE d.turn_count_at_digest >= s.turn_count{and_s}",
                params_s,
            ).fetchone()[0]
        finally:
            conn.close()

        repo_counts, host_counts, branch_counts, cwd_counts, model_counts = {}, {}, {}, {}, {}
        dates: List[str] = []
        for r in rows:
            if r["cwd"]:
                cwd_counts[r["cwd"]] = cwd_counts.get(r["cwd"], 0) + 1
            if r["model"]:
                model_counts[r["model"]] = model_counts.get(r["model"], 0) + 1
            if r["updated_at"]:
                dates.append(format_local_ts(r["updated_at"]))
            for k in json.loads(r["repos_json"] or "[]"):
                repo_counts[k] = repo_counts.get(k, 0) + 1
            for k in json.loads(r["hosts_json"] or "[]"):
                host_counts[k] = host_counts.get(k, 0) + 1
            for k in json.loads(r["branches_json"] or "[]"):
                branch_counts[k] = branch_counts.get(k, 0) + 1

        return {
            "total_sessions": len(rows),
            "up_to_date_digests": digest_count,
            "earliest_session": min(dates) if dates else "",
            "latest_session": max(dates) if dates else "",
            "repos": repo_counts,
            "hosts": host_counts,
            "branches": branch_counts,
            "cwds": cwd_counts,
            "models": model_counts,
        }

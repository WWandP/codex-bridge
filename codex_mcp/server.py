"""MCP stdio JSON-RPC server and tool handlers for Codex sessions."""

from __future__ import annotations

from collections import OrderedDict
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import Settings
from .formatting import format_local_ts, format_toon_table, latest_iso_ts, parse_iso_ts, safe_xml_body, yaml_scalar
from .parser import inspect_session_tail, parse_rollout, render_session_transcript
from .store import SessionStore

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_codex_sessions",
        "description": (
            "List recent local OpenAI Codex conversations from the local SQLite index "
            "(synced incrementally with ~/.codex/sessions and archived_sessions)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Maximum sessions (default 20, max 100).", "default": 20},
                "cwd_filter": {"type": "string", "description": "Substring filter on workspace path (cwd)."},
                "repo_filter": {"type": "string", "description": "Filter on detected repo names or git root."},
                "host_filter": {"type": "string", "description": "Filter on detected SSH/remote host names."},
                "days": {"type": "integer", "description": "Only list sessions modified within last N days."},
                "include_archived": {"type": "boolean", "description": "Include archived sessions (default true).", "default": True},
            },
        },
    },
    {
        "name": "search_codex_sessions",
        "description": (
            "Search local OpenAI Codex conversations using SQLite FTS5 and domain synonym expansion."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword(s) to search for."},
                "limit": {"type": "integer", "description": "Max results (default 10, max 50).", "default": 10},
                "cwd_filter": {"type": "string", "description": "Substring filter on cwd."},
                "repo_filter": {"type": "string", "description": "Filter on detected repo names or git root."},
                "host_filter": {"type": "string", "description": "Filter on detected host names."},
                "days": {"type": "integer", "description": "Only search sessions modified within last N days."},
                "expand_synonyms": {"type": "boolean", "description": "Enable domain synonym expansion (default true).", "default": True},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_codex_session",
        "description": (
            "Read and clean a local OpenAI Codex session transcript into AI-optimized XML+YAML+Markdown "
            "(or plain Markdown). Supports incremental follow-up reading via only_new=true or since_turn."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session UUID, unique prefix, or 'latest' (default 'latest').", "default": "latest"},
                "detail_level": {
                    "type": "string",
                    "enum": ["summary", "conversation", "full"],
                    "description": "'summary' (user+final), 'conversation' (folded semantic tools, default), or 'full' (tool previews).",
                    "default": "conversation",
                },
                "include_tools": {"type": "boolean", "description": "Include folded semantic tool summary in conversation mode.", "default": True},
                "max_chars": {"type": "integer", "description": "Max characters before Head+Tail compaction (default 60000).", "default": 60000},
                "turn_start": {"type": "integer", "description": "Optional 1-based start turn."},
                "turn_end": {"type": "integer", "description": "Optional 1-based end turn."},
                "last_turns": {"type": "integer", "description": "Optional: return only the last N turns."},
                "since_turn": {"type": "integer", "description": "Optional 1-based turn number: return turns >= since_turn."},
                "only_new": {
                    "type": "boolean",
                    "description": "Return only new turns/replies since last read in this session (or since saved digest).",
                    "default": False,
                },
                "output_format": {
                    "type": "string",
                    "enum": ["ai", "markdown"],
                    "description": "'ai' (XML boundaries + YAML meta, default) or 'markdown'.",
                    "default": "ai",
                },
            },
        },
    },
    {
        "name": "search_in_session",
        "description": "Search within a single Codex session and return matching turn numbers, roles, and snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword(s) to search within the session."},
                "session_id": {"type": "string", "description": "Session UUID, unique prefix, or 'latest'.", "default": "latest"},
                "max_matches": {"type": "integer", "description": "Max matching turns (default 15, max 50).", "default": 15},
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_facets",
        "description": "List aggregated repos, hosts, branches, cwds, models, date range, and digest coverage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Optional filter to recent N days."},
            },
        },
    },
    {
        "name": "save_session_digest",
        "description": "Save or update a concise structured digest for a Codex session in SQLite.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session UUID, prefix, or 'latest'.", "default": "latest"},
                "summary": {"type": "string", "description": "Concise 200-500 char summary of goals, outcomes, and conclusions."},
                "title": {"type": "string", "description": "Optional concise title override."},
                "key_decisions": {"type": "string", "description": "Optional key decisions and trade-offs."},
                "modified_files": {"type": "string", "description": "Optional comma-separated modified files/branches."},
                "pitfalls": {"type": "string", "description": "Optional pitfalls, errors encountered, and fixes."},
                "status": {"type": "string", "description": "Work status, e.g. 'done' or 'wip' (default 'done').", "default": "done"},
                "generator": {"type": "string", "description": "Digest author/model (default 'gemini').", "default": "gemini"},
            },
            "required": ["summary"],
        },
    },
    {
        "name": "get_session_digests",
        "description": "Retrieve stored session digests for reports, or list missing/stale digests (only_missing=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Filter to recent N days."},
                "repo_filter": {"type": "string", "description": "Filter on repository names."},
                "host_filter": {"type": "string", "description": "Filter on host names."},
                "cwd_filter": {"type": "string", "description": "Filter on cwd."},
                "only_missing": {"type": "boolean", "description": "List sessions missing or stale digests.", "default": False},
                "limit": {"type": "integer", "description": "Max records (default 30, max 100).", "default": 30},
            },
        },
    },
    {
        "name": "get_session_status",
        "description": (
            "Ultra-lightweight status check for a Codex session (reads only the rollout tail). "
            "Returns running/idle state, turn count, true last_updated_at, unread status, current activity, and latest commit. "
            "Optionally waits up to wait_seconds (max 60) for a running session to become idle."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session UUID, unique prefix, or 'latest' (default 'latest').", "default": "latest"},
                "wait_seconds": {
                    "type": "integer",
                    "description": "Optional max seconds (0-60) to poll until a running session becomes idle (default 0).",
                    "default": 0,
                },
            },
        },
    },
    {
        "name": "handoff_to_codex",
        "description": (
            "Send a concise handoff message back into an existing Codex session "
            "via `codex queue` and/or system clipboard (pbcopy / wl-copy / xclip / clip). Set auto_resume=true to also trigger "
            "`codex queue --resume` on the local daemon without manually clicking in Codex. Use ONLY when explicitly requested."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Concise handoff instructions/decisions/constraints for Codex."},
                "session_id": {"type": "string", "description": "Target session UUID, prefix, or 'latest'.", "default": "latest"},
                "mode": {"type": "string", "enum": ["queue", "clipboard", "both"], "default": "both"},
                "auto_resume": {"type": "boolean", "description": "Pass --resume to `codex queue` to auto-trigger execution (default false).", "default": False},
            },
            "required": ["message"],
        },
    },
]


class CodexMcpServer:
    """Stateless-friendly MCP server instance holding per-conversation read watermarks."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = SessionStore(settings)
        self.read_watermarks: Dict[str, Tuple[int, int]] = {}
        self._rollout_cache: "OrderedDict[Tuple[str, float, int], Dict[str, Any]]" = OrderedDict()
        self.handlers: Dict[str, Callable[[Dict[str, Any]], str]] = {
            "list_codex_sessions": self.list_codex_sessions,
            "search_codex_sessions": self.search_codex_sessions,
            "read_codex_session": self.read_codex_session,
            "search_in_session": self.search_in_session,
            "list_facets": self.list_facets,
            "save_session_digest": self.save_session_digest,
            "get_session_digests": self.get_session_digests,
            "get_session_status": self.get_session_status,
            "handoff_to_codex": self.handoff_to_codex,
        }

    def _get_parsed_rollout(self, meta: Dict[str, Any]) -> Dict[str, Any]:
        """Return parsed rollout from a small LRU cache keyed by (file_path, mtime, size)."""
        fp = str(meta["file_path"])
        key = (fp, float(meta.get("mtime") or 0.0), int(meta.get("size") or 0))
        cached = self._rollout_cache.get(key)
        if cached is not None:
            self._rollout_cache.move_to_end(key)
            return cached
        parsed = parse_rollout(Path(fp), self.settings.codex_home, collect_items=True)
        for stale in [k for k in self._rollout_cache if k[0] == fp]:
            del self._rollout_cache[stale]
        self._rollout_cache[key] = parsed
        while len(self._rollout_cache) > 8:
            self._rollout_cache.popitem(last=False)
        return parsed

    def list_codex_sessions(self, args: Dict[str, Any]) -> str:
        limit = max(1, min(int(args.get("limit", 20)), 100))
        rows = self.store.list_sessions(
            limit=limit,
            cwd_filter=(args.get("cwd_filter") or "").strip(),
            repo_filter=(args.get("repo_filter") or "").strip(),
            host_filter=(args.get("host_filter") or "").strip(),
            days=args.get("days"),
            include_archived=bool(args.get("include_archived", True)),
        )
        if not rows:
            return f"No Codex sessions found under `{self.settings.codex_home}`."

        toon_rows = [
            [
                r["session_id"],
                format_local_ts(r["updated_at"]),
                r["turn_count"],
                r["model"] or "unknown",
                "|".join(json.loads(r["repos_json"] or "[]")),
                "|".join(json.loads(r["hosts_json"] or "[]")),
                r["cwd"] or "unknown",
                r["thread_name"] or "(untitled)",
                r["first_user_message"] or "",
            ]
            for r in rows
        ]
        return format_toon_table(
            "sessions",
            ["session_id", "updated_at", "turns", "model", "repos", "hosts", "cwd", "title", "first_prompt"],
            toon_rows,
        )

    @staticmethod
    def _extract_snippets(haystack: str, fallback_prompt: str, terms: List[str]) -> List[str]:
        snippets: List[str] = []
        for line in (haystack or "").splitlines():
            low = line.lower()
            for t in terms:
                pos = low.find(t)
                if pos != -1:
                    snippets.append(f"...{line[max(0, pos - 60) : min(len(line), pos + 140)]}...")
                    break
            if len(snippets) >= 3:
                break
        if not snippets and fallback_prompt:
            snippets.append(f"[Prompt] {fallback_prompt}")
        return snippets

    def search_codex_sessions(self, args: Dict[str, Any]) -> str:
        query = (args.get("query") or "").strip()
        if not query:
            raise ValueError("`query` must be a non-empty string.")
        hits, highlight_terms = self.store.search_hybrid(
            query=query,
            limit=max(1, min(int(args.get("limit", 10)), 50)),
            cwd_filter=(args.get("cwd_filter") or "").strip(),
            repo_filter=(args.get("repo_filter") or "").strip(),
            host_filter=(args.get("host_filter") or "").strip(),
            days=args.get("days"),
            expand_synonyms=bool(args.get("expand_synonyms", True)),
        )
        if not hits:
            return f"No Codex sessions matched query `{query}`."
        toon_rows = [
            [
                r["session_id"],
                format_local_ts(r["updated_at"]),
                r["turn_count"],
                "|".join(json.loads(r["repos_json"] or "[]")),
                via,
                r["thread_name"] or r["first_user_message"] or "(untitled)",
                " | ".join(self._extract_snippets(r["searchable_text"], r["first_user_message"], highlight_terms)),
            ]
            for r, via in hits
        ]
        return format_toon_table(
            "matches",
            ["session_id", "updated_at", "turns", "repos", "match_via", "title", "snippets"],
            toon_rows,
        )

    def read_codex_session(self, args: Dict[str, Any]) -> str:
        session_id = (args.get("session_id") or "latest").strip()
        detail_level = (args.get("detail_level") or "conversation").strip().lower()
        if detail_level not in ("summary", "conversation", "full"):
            raise ValueError("`detail_level` must be one of: summary, conversation, full.")
        output_format = (args.get("output_format") or "ai").strip().lower()
        if output_format not in ("ai", "markdown"):
            raise ValueError("`output_format` must be 'ai' or 'markdown'.")

        only_new = bool(args.get("only_new", False))
        meta = self.store.resolve_session_meta(session_id, include_digest=only_new)
        if meta is None:
            return f"No Codex sessions found under `{self.settings.codex_home}`."

        saved_from_meta = meta.pop("_saved_digest", None)
        all_turns = self._get_parsed_rollout(meta)["turns"]
        sid = meta["session_id"]
        turn_start, turn_end, last_turns, since_turn = (
            args.get("turn_start"),
            args.get("turn_end"),
            args.get("last_turns"),
            args.get("since_turn"),
        )

        prior_digest: Optional[Dict[str, Any]] = None
        incremental_note = ""
        selected = all_turns

        if last_turns is not None and int(last_turns) > 0:
            selected = all_turns[-int(last_turns) :]
        elif turn_start is not None or turn_end is not None:
            s = max(1, int(turn_start or 1))
            e = int(turn_end or len(all_turns))
            selected = [t for t in all_turns if s <= t["turn_num"] <= e]
        elif since_turn is not None and int(since_turn) > 0:
            st = int(since_turn)
            selected = [t for t in all_turns if t["turn_num"] >= st]
            incremental_note = f"incremental_from_turn: {st}"
        elif only_new:
            wm = self.read_watermarks.get(sid)
            if wm is not None:
                wm_turn, wm_items = wm
                start_from = wm_turn + 1
                for t in all_turns:
                    if t["turn_num"] == wm_turn and len(t["items"]) > wm_items:
                        start_from = wm_turn
                        break
                selected = [t for t in all_turns if t["turn_num"] >= start_from]
                incremental_note = f"incremental_from_turn: {start_from} (watermark={wm_turn})"
                if not selected:
                    return (
                        f'<codex_session id="{sid}">\n<meta>\ntitle: {yaml_scalar(meta.get("thread_name") or sid)}\n'
                        f"turns_total: {len(all_turns)}\nalready_read_up_to: {wm_turn}\n</meta>\n"
                        f"<note>No new turns or replies since turn {wm_turn}.</note>\n</codex_session>"
                    )
            else:
                saved = saved_from_meta
                if saved and int(saved.get("turn_count_at_digest") or 0) > 0:
                    cov = int(saved["turn_count_at_digest"])
                    prior_digest = saved
                    selected = [t for t in all_turns if t["turn_num"] > cov]
                    incremental_note = f"incremental_after_digest_turn: {cov}"
                    if not selected:
                        return (
                            f'<codex_session id="{sid}">\n<meta>\ntitle: {yaml_scalar(meta.get("thread_name") or sid)}\n'
                            f"turns_total: {len(all_turns)}\ndigest_covers_up_to: {cov}\n</meta>\n"
                            f'<prior_digest covered_turns="1..{cov}">\n{safe_xml_body(saved["summary"])}\n</prior_digest>\n'
                            f"<note>No new turns since saved digest (turn {cov}).</note>\n</codex_session>"
                        )

        if selected:
            tail_t = selected[-1]
            new_wm = (tail_t["turn_num"], len(tail_t["items"]))
            prev_wm = self.read_watermarks.get(sid)
            if prev_wm is None or new_wm > prev_wm:
                self.read_watermarks[sid] = new_wm

        return render_session_transcript(
            all_turns=all_turns,
            selected=selected,
            meta=meta,
            detail_level=detail_level,
            include_tools=bool(args.get("include_tools", True)),
            max_chars=int(args.get("max_chars", 60000)),
            output_format=output_format,
            incremental_note=incremental_note,
            prior_digest=prior_digest,
        )

    def search_in_session(self, args: Dict[str, Any]) -> str:
        query = (args.get("query") or "").strip()
        if not query:
            raise ValueError("`query` must be a non-empty string.")
        meta = self.store.resolve_session_meta((args.get("session_id") or "latest").strip())
        if meta is None:
            return f"No Codex sessions found under `{self.settings.codex_home}`."

        max_matches = max(1, min(int(args.get("max_matches", 15)), 50))
        terms = [t.lower() for t in query.split() if t.strip()]
        turns = self._get_parsed_rollout(meta)["turns"]
        rows: List[List[Any]] = []
        for t in turns:
            blocks: List[Tuple[str, str]] = [("user", t["user_text"])] if t["user_text"] else []
            for kind, data in t["items"]:
                if kind == "final":
                    blocks.append(("final", data))
                elif kind == "commentary":
                    blocks.append(("work", data[1]))
            joined = "\n".join(txt for _, txt in blocks).lower()
            if not all(term in joined for term in terms):
                continue
            for role, txt in blocks:
                low = txt.lower()
                pos = next((p for term in terms if (p := low.find(term)) != -1), -1)
                if pos != -1:
                    rows.append([t["turn_num"], role, f"...{txt[max(0, pos - 60) : min(len(txt), pos + 140)]}..."])
                    break
            if len(rows) >= max_matches:
                break

        if not rows:
            return f"No turns in session `{meta['session_id']}` matched `{query}`."
        return format_toon_table("turn_matches", ["turn", "role", "snippet"], rows)

    def list_facets(self, args: Dict[str, Any]) -> str:
        f = self.store.collect_facets(days=args.get("days"))

        def _top_yaml(d: Dict[str, int], limit: int = 15) -> List[str]:
            return [f"  {yaml_scalar(k)}: {v}" for k, v in sorted(d.items(), key=lambda x: (-x[1], x[0]))[:limit]]

        lines = [
            "<codex_facets>",
            f"total_sessions: {f['total_sessions']}",
            f"up_to_date_digests: {f['up_to_date_digests']}",
        ]
        if f["earliest_session"]:
            lines.append(f"earliest_session: {yaml_scalar(f['earliest_session'])}")
            lines.append(f"latest_session: {yaml_scalar(f['latest_session'])}")
        for key, lim in (("repos", 15), ("hosts", 10), ("branches", 15), ("cwds", 10), ("models", 10)):
            if f[key]:
                lines.append(f"{key}:")
                lines.extend(_top_yaml(f[key], lim))
        lines.append("</codex_facets>")
        return "\n".join(lines)

    def save_session_digest(self, args: Dict[str, Any]) -> str:
        summary = (args.get("summary") or "").strip()
        if not summary:
            raise ValueError("`summary` must be a non-empty string.")
        try:
            sid, title, turns = self.store.save_digest(
                session_id=(args.get("session_id") or "latest").strip(),
                summary=summary,
                title=(args.get("title") or "").strip(),
                key_decisions=(args.get("key_decisions") or "").strip(),
                modified_files=(args.get("modified_files") or "").strip(),
                pitfalls=(args.get("pitfalls") or "").strip(),
                status=(args.get("status") or "done").strip(),
                generator=(args.get("generator") or "gemini").strip(),
            )
        except ValueError as exc:
            if "No Codex sessions found" in str(exc):
                return str(exc)
            raise
        return f"Saved digest for session `{sid}` (`{title}`, turns={turns})."

    def get_session_digests(self, args: Dict[str, Any]) -> str:
        only_missing = bool(args.get("only_missing", False))
        rows = self.store.get_digests(
            days=args.get("days"),
            repo_filter=(args.get("repo_filter") or "").strip(),
            host_filter=(args.get("host_filter") or "").strip(),
            cwd_filter=(args.get("cwd_filter") or "").strip(),
            only_missing=only_missing,
            limit=max(1, min(int(args.get("limit", 30)), 100)),
        )
        if only_missing:
            if not rows:
                return "All matching Codex sessions already have up-to-date digests."
            return format_toon_table(
                "missing_digests",
                ["session_id", "updated_at", "turns_change", "repos", "title"],
                [
                    [
                        r["session_id"],
                        format_local_ts(r["updated_at"]),
                        f"{r['digest_turns']}->{r['turn_count']}",
                        "|".join(json.loads(r["repos_json"] or "[]")),
                        r["thread_name"] or r["first_user_message"] or "(untitled)",
                    ]
                    for r in rows
                ],
            )
        if not rows:
            return "No saved session digests found matching filters. Use `only_missing=true` to see sessions needing digests."

        blocks: List[str] = [f'<session_digests count="{len(rows)}">']
        for r in rows:
            stale = r["current_turns"] > r["turn_count_at_digest"]
            blocks.extend(
                [
                    f'<digest session_id="{r["session_id"]}" status="{r["status"]}" stale="{str(stale).lower()}">',
                    f"title: {yaml_scalar(r['title'])}",
                    f"session_updated_at: {yaml_scalar(format_local_ts(r['session_updated_at']))}",
                    f"turns_covered: {r['turn_count_at_digest']}/{r['current_turns']}",
                    f"repos: {r['repos_json']} | hosts: {r['hosts_json']}",
                    f"generator: {yaml_scalar(r['generator'])}",
                    f"summary: {yaml_scalar(r['summary'])}",
                ]
            )
            for opt in ("key_decisions", "modified_files", "pitfalls"):
                if r[opt]:
                    blocks.append(f"{opt}: {yaml_scalar(r[opt])}")
            blocks.append("</digest>")
        blocks.append("</session_digests>")
        return "\n".join(blocks)

    def get_session_status(self, args: Dict[str, Any]) -> str:
        session_id = (args.get("session_id") or "latest").strip()
        wait_seconds = max(0, min(int(args.get("wait_seconds") or 0), 60))

        meta = self.store.resolve_session_meta(session_id)
        if meta is None:
            return f"No Codex sessions found under `{self.settings.codex_home}`."

        sid = meta["session_id"]
        fp = Path(meta["file_path"])
        tail = inspect_session_tail(fp)
        waited = 0.0
        if wait_seconds > 0 and tail["state"] == "running":
            deadline = time.monotonic() + wait_seconds
            start_ts = time.monotonic()
            while tail["state"] == "running" and time.monotonic() < deadline:
                time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))
                tail = inspect_session_tail(fp)
            waited = round(time.monotonic() - start_ts, 1)
            refreshed = self.store.resolve_session_meta(sid)
            if refreshed is not None:
                meta = refreshed

        last_iso = latest_iso_ts(meta.get("updated_at") or "", tail.get("last_timestamp") or "")
        last_epoch = parse_iso_ts(last_iso)
        idle_secs = max(0, int(dt.datetime.now(dt.timezone.utc).timestamp() - last_epoch)) if last_epoch is not None else -1
        turns_total = int(meta.get("turn_count") or 0)
        wm = self.read_watermarks.get(sid)

        lines = [
            f'<codex_status id="{sid}">',
            f"title: {yaml_scalar(meta.get('thread_name') or sid)}",
            f"state: {tail['state']}",
            f"last_event: {tail['last_event']}",
            f"turns_total: {turns_total}",
            f"last_updated_at: {yaml_scalar(format_local_ts(last_iso))}",
        ]
        if idle_secs >= 0:
            lines.append(f"seconds_since_last_activity: {idle_secs}")
        if waited > 0:
            lines.append(f"waited_seconds: {waited}")
        if wm is not None:
            lines.append(f"read_watermark_turn: {wm[0]}")
            has_unread = turns_total > wm[0] or tail["state"] == "running"
            lines.append(f"has_unread: {str(has_unread).lower()}")
        if tail["state"] == "running" and tail.get("current_activity"):
            lines.append(f"current_activity: {yaml_scalar(tail['current_activity'])}")
        if tail.get("latest_commit"):
            lines.append(f"latest_commit: {yaml_scalar(tail['latest_commit'])}")
        if tail["state"] != "running" and tail.get("last_final_preview"):
            lines.append(f"last_final_preview: {yaml_scalar(tail['last_final_preview'])}")
        lines.append("</codex_status>")
        return "\n".join(lines)

    @staticmethod
    def _copy_to_clipboard(message: str) -> Optional[str]:
        """Copy text to system clipboard across macOS, Linux (Wayland/X11), and Windows."""
        candidates = [
            (["pbcopy"], "pbcopy"),
            (["/usr/bin/pbcopy"], "pbcopy"),
            (["wl-copy"], "wl-copy"),
            (["xclip", "-selection", "clipboard"], "xclip"),
            (["xsel", "--clipboard", "--input"], "xsel"),
            (["clip"], "clip"),
        ]
        for cmd, label in candidates:
            exe = cmd[0]
            resolved = exe if Path(exe).is_file() else shutil.which(exe)
            if resolved:
                subprocess.run([resolved, *cmd[1:]], input=message, text=True, check=True, timeout=5)
                return label
        return None

    @staticmethod
    def find_codex_bin() -> Optional[str]:
        found = shutil.which("codex")
        if found:
            return found
        for cand in (
            "/opt/homebrew/bin/codex",
            "/usr/local/bin/codex",
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
        ):
            if Path(cand).is_file():
                return cand
        return None

    def handoff_to_codex(self, args: Dict[str, Any]) -> str:
        message = (args.get("message") or "").strip()
        if not message:
            raise ValueError("`message` must be a non-empty string.")
        mode = (args.get("mode") or "both").strip().lower()
        if mode not in ("queue", "clipboard", "both"):
            raise ValueError("`mode` must be one of: queue, clipboard, both.")
        auto_resume = bool(args.get("auto_resume", False))

        meta = self.store.resolve_session_meta((args.get("session_id") or "latest").strip())
        if meta is None:
            return f"No Codex sessions found under `{self.settings.codex_home}`."
        sid, title = meta["session_id"], meta.get("thread_name") or meta["session_id"]

        results: List[str] = []
        if mode in ("clipboard", "both"):
            clip_tool = self._copy_to_clipboard(message)
            if clip_tool:
                results.append(f"copied to clipboard (`{clip_tool}`)")
            elif mode == "clipboard":
                raise RuntimeError("No clipboard utility found (`pbcopy`, `wl-copy`, `xclip`, `xsel`, or `clip`).")

        if mode in ("queue", "both"):
            codex_bin = self.find_codex_bin()
            if not codex_bin:
                if mode == "queue":
                    raise RuntimeError("`codex` CLI binary not found.")
                results.append("`codex` CLI not found (skipped queue)")
            else:
                cmd = [codex_bin, "queue", "--thread", sid, "--message", message]
                if auto_resume:
                    cmd.append("--resume")
                proc = subprocess.run(cmd, text=True, capture_output=True, timeout=15)
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()
                    if mode == "queue":
                        raise RuntimeError(f"`codex queue` failed ({proc.returncode}): {err}")
                    results.append(f"`codex queue` failed ({err}); fallback remains in clipboard")
                else:
                    results.append((proc.stdout or "").strip() or f"queued for {sid}")
                    if not auto_resume:
                        results.append(
                            "note: message is placed in the session's pending queue (open Codex windows show it without auto-running until you send/trigger it)"
                        )
        return f"Handoff to Codex session `{sid}` (`{title}`): " + "; ".join(results)

    def handle_request(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Handle a single JSON-RPC 2.0 request."""
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        if req_id is None:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "codex-bridge", "version": "0.2.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = params.get("name")
            handler = self.handlers.get(name)
            if not handler:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
            try:
                text = handler(params.get("arguments") or {})
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}], "isError": False}}
            except Exception as exc:
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}}
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    def serve_stdio(self) -> int:
        """Run the blocking JSON-RPC 2.0 stdio loop."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            if isinstance(req, dict):
                resp = self.handle_request(req)
                if resp is not None:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
        return 0

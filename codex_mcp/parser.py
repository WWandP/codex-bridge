"""Codex JSONL parser, boilerplate/attachment cleaner, semantic tool classifier, and renderer."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from .config import (
    AGENTS_MD_RE,
    BOILERPLATE_TAG_RE,
    BRANCH_RE,
    EXEC_CMD_EXTRACT_RE,
    FINAL_COMMIT_RE,
    GIT_COMMIT_OUT_RE,
    GIT_DIFF_HEADER_RE,
    GIT_DIFF_STAT_FILE_RE,
    GIT_MODE_FILE_RE,
    GIT_URL_REPO_RE,
    IGNORED_BRANCHES,
    IGNORED_HOST_TOKENS,
    IGNORED_REPO_NAMES,
    PASTED_FILE_RE,
    PATCH_FILE_RE,
    SSH_HOST_RE,
    TILDE_REPO_RE,
    TOOL_ERROR_RE,
    UUID_RE,
)
from .formatting import format_local_ts, is_under_root, latest_iso_ts, safe_xml_body, yaml_scalar


def session_id_from_path(path: Path) -> str:
    m = UUID_RE.search(path.name)
    return m.group(1) if m else path.stem


def extract_text_blocks(content: Any) -> str:
    """Extract readable text from Codex message content blocks."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for item in content:
        if isinstance(item, str) and item.strip():
            parts.append(item.strip())
        elif isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


def inline_pasted_attachments(text: str, codex_home: Path, max_chars: int = 12000) -> str:
    """Inline ~/.codex/attachments pasted text files referenced in Codex user messages."""
    if not text or "pasted text file:" not in text.lower():
        return text

    def _replace(match: re.Match) -> str:
        raw_path = match.group(1).strip().strip("'\"").rstrip(".")
        if not raw_path:
            return match.group(0)
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute() or not is_under_root(candidate, codex_home) or not candidate.is_file():
            return match.group(0)
        try:
            content = candidate.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return match.group(0)
        if not content:
            return match.group(0)
        if len(content) > max_chars:
            content = content[:max_chars] + f"\n... [pasted attachment truncated at {max_chars} chars]"
        return f"\n[Pasted Attachment: {candidate.name}]\n{content}\n"

    updated = PASTED_FILE_RE.sub(_replace, text)
    updated = re.sub(r"Referenced pasted text files:\s*\n+", "", updated, flags=re.IGNORECASE)
    return updated.strip()


def clean_user_text(text: str, codex_home: Path, inline_attachments: bool = True) -> str:
    """Strip Codex system wrappers and optionally inline pasted text attachments."""
    cleaned = BOILERPLATE_TAG_RE.sub("", text)
    cleaned = AGENTS_MD_RE.sub("", cleaned)
    if inline_attachments:
        cleaned = inline_pasted_attachments(cleaned, codex_home)
    return cleaned.strip()


def extract_tool_cmd_preview(payload: Dict[str, Any]) -> str:
    """Extract a concise single-line preview of a tool's input/command."""
    raw_input = payload.get("input") if "input" in payload else payload.get("arguments")
    if isinstance(raw_input, dict):
        cmd = raw_input.get("cmd") or raw_input.get("command") or raw_input.get("path")
        raw_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd or json.dumps(raw_input, ensure_ascii=False))
    else:
        raw_str = str(raw_input or "")
        m = EXEC_CMD_EXTRACT_RE.search(raw_str)
        if m:
            raw_str = m.group(2)
    one_line = " ".join(raw_str.split())
    return one_line[:117] + "..." if len(one_line) > 120 else one_line


def classify_tool_call(tool_name: str, payload: Dict[str, Any]) -> str:
    """Classify a Codex tool call into a high-signal semantic category."""
    low = (tool_name or "").lower()
    if low in ("wait", "sleep", "wait_agent"):
        return "wait"
    if low in ("update_plan", "plan_update") or "sequential" in low:
        return "scaffold"
    if low in ("apply_patch", "write_file", "edit_file", "replace_file_content", "create_file"):
        return "edit"
    if low in ("read_file", "view_file", "open_file"):
        return "read"
    if low in ("web_search", "search_web", "web_fetch", "fetch_url", "read_url_content"):
        return "web"
    if low in ("spawn_agent", "followup_task", "send_message"):
        return "subagent"

    if low in ("exec", "exec_command", "shell_command", "shell", "bash"):
        raw = payload.get("input") if "input" in payload else payload.get("arguments")
        cmd_text = (json.dumps(raw, ensure_ascii=False) if isinstance(raw, dict) else str(raw or "")).lower()
        if "apply_patch" in cmd_text or "*** update file:" in cmd_text or "*** add file:" in cmd_text:
            return "edit"
        if any(tok in cmd_text for tok in ("pytest", "cargo test", "npm test", "vitest", "go test", "unittest")):
            return "test"
        if "git " in cmd_text:
            return "git"
        if any(tok in cmd_text for tok in ("rg ", "grep ", "find ", "fd ")):
            return "search"
        if any(tok in cmd_text for tok in ("cat ", "head ", "tail ", "sed -n", "ls ")):
            return "read"
        return "exec"

    return low or "tool"


def extract_modified_files(tool_name: str, payload: Dict[str, Any]) -> List[str]:
    """Extract modified/created/deleted file paths from patch or write payloads."""
    raw_input = payload.get("input") if "input" in payload else payload.get("arguments")
    files: List[str] = []
    if isinstance(raw_input, str):
        for m in PATCH_FILE_RE.finditer(raw_input):
            p = m.group(1).strip()
            if p and p not in files:
                files.append(p)
        if not files and tool_name in ("write_file", "edit_file", "apply_patch"):
            try:
                parsed = json.loads(raw_input)
                if isinstance(parsed, dict):
                    raw_input = parsed
            except json.JSONDecodeError:
                pass
    if isinstance(raw_input, dict):
        for key in ("cmd", "command", "patch", "input"):
            val = raw_input.get(key)
            if isinstance(val, str):
                for m in PATCH_FILE_RE.finditer(val):
                    p = m.group(1).strip()
                    if p and p not in files:
                        files.append(p)
        for key in ("path", "file_path", "TargetFile", "file"):
            val = raw_input.get(key)
            if isinstance(val, str) and val.strip() and val.strip() not in files:
                files.append(val.strip())
    return files


def _unwrap_json_output(text: str) -> str:
    """Unwrap JSON-encoded tool output wrappers such as js_repl/exec_command {'output': '...'}."""
    s = text.strip()
    if not s or not s.startswith("{"):
        return text
    try:
        obj = json.loads(s)
        if isinstance(obj, dict) and isinstance(obj.get("output"), str):
            return obj["output"]
    except json.JSONDecodeError:
        pass
    return text


def _output_to_text(payload: Dict[str, Any]) -> str:
    output = payload.get("output")
    if isinstance(output, list):
        parts: List[str] = []
        for item in output:
            if isinstance(item, str) and item.strip():
                parts.append(_unwrap_json_output(item))
            elif isinstance(item, dict):
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    parts.append(_unwrap_json_output(txt))
        return "\n".join(parts).strip()
    if isinstance(output, str):
        return _unwrap_json_output(output).strip()
    return json.dumps(output, ensure_ascii=False) if output is not None else ""


def extract_git_artifacts_from_output(
    cmd_preview: str, output_text: str
) -> Tuple[List[str], List[str], List[str]]:
    """Extract (commits, modified_files, branches) from git command outputs (including remote SSH)."""
    commits: List[str] = []
    files: List[str] = []
    branches: List[str] = []
    if not output_text:
        return commits, files, branches

    for m in GIT_COMMIT_OUT_RE.finditer(output_text):
        branch, sha, subj = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        if subj.startswith("("):
            continue
        entry = f"{branch} {sha}: {subj[:72]}"
        if entry not in commits:
            commits.append(entry)
        if branch.lower() not in IGNORED_BRANCHES and "/" in branch and branch not in branches:
            branches.append(branch)

    low_cmd = (cmd_preview or "").lower()
    is_commit_out = bool(commits) and ("file changed" in output_text or "files changed" in output_text)
    is_worktree_diff = (
        ("git diff" in low_cmd or "git status" in low_cmd)
        and "git show" not in low_cmd
        and "git log" not in low_cmd
    )

    if is_commit_out or is_worktree_diff:
        for m in GIT_DIFF_STAT_FILE_RE.finditer(output_text):
            p = m.group(1).strip()
            if p and not p.startswith("...") and p not in files:
                files.append(p)
        for m in GIT_MODE_FILE_RE.finditer(output_text):
            p = m.group(1).strip()
            if p and p not in files:
                files.append(p)
        if is_worktree_diff:
            for m in GIT_DIFF_HEADER_RE.finditer(output_text):
                p = m.group(2).strip()
                if p and p != "/dev/null" and p not in files:
                    files.append(p)

    return commits, files, branches


def extract_git_artifacts_from_final(
    text: str, existing_commits: List[str]
) -> Tuple[List[str], List[str]]:
    """Extract branch names and fallback commit hashes mentioned in a <final> answer."""
    commits: List[str] = []
    branches: List[str] = []
    if not text:
        return commits, branches

    seen_shas = set()
    for c in existing_commits:
        for tok in c.split():
            clean_tok = tok.rstrip(":")
            if len(clean_tok) >= 7 and all(ch in "0123456789abcdef" for ch in clean_tok.lower()):
                seen_shas.add(clean_tok[:7].lower())

    for m in FINAL_COMMIT_RE.finditer(text):
        sha = m.group(1).strip()
        if sha[:7].lower() not in seen_shas:
            seen_shas.add(sha[:7].lower())
            commits.append(sha)
    for m in BRANCH_RE.finditer(text):
        b = m.group(1).strip()
        if b.lower() not in IGNORED_BRANCHES and len(b.split("/", 1)[-1]) >= 3 and b not in branches:
            branches.append(b)
    return commits, branches


def detect_tool_error(payload: Dict[str, Any], output_text: Optional[str] = None) -> Optional[str]:
    """Return a short error tag when a tool output reports a failure."""
    text = _output_to_text(payload) if output_text is None else output_text
    if not text:
        return None
    m = TOOL_ERROR_RE.search(text)
    if m:
        return f"exit {m.group(1)}"
    if "Traceback (most recent call last):" in text:
        return "traceback"
    return None


def find_git_root_name(cwd: str) -> str:
    """Resolve local git repo root directory name by walking up from cwd."""
    if not cwd:
        return ""
    try:
        cur = Path(cwd).expanduser()
        if not cur.is_dir():
            return ""
        for p in [cur, *cur.parents]:
            if (p / ".git").exists():
                return p.name
    except OSError:
        pass
    return ""


def extract_facets(cwd: str, title: str, text: str, tool_cmds: List[str]) -> Tuple[str, List[str], List[str], List[str]]:
    """Extract git_root, repo names, SSH hosts, and branch names from session data."""
    git_root = find_git_root_name(cwd)
    repos: List[str] = [git_root] if git_root else []
    hosts: List[str] = []
    branches: List[str] = []

    def _add(target: List[str], val: str) -> None:
        v = val.strip()
        if v and v not in target:
            target.append(v)

    combined = "\n".join([title, text, *tool_cmds])
    for m in SSH_HOST_RE.finditer(combined):
        h = m.group(1)
        if not h.startswith("-") and h.lower() not in IGNORED_HOST_TOKENS and "=" not in h and "..." not in h and not h.isdigit():
            _add(hosts, h)
    for m in BRANCH_RE.finditer(combined):
        b = m.group(1)
        if b.lower() not in IGNORED_BRANCHES and len(b.split("/", 1)[-1]) >= 3:
            _add(branches, b)
    for cmd in tool_cmds:
        for m in GIT_URL_REPO_RE.finditer(cmd):
            name = m.group(1)
            if name.lower() not in IGNORED_REPO_NAMES and "..." not in name:
                _add(repos, name)
    for m in TILDE_REPO_RE.finditer(combined):
        cand = m.group(1)
        if cand.lower() not in IGNORED_REPO_NAMES and not cand.startswith(".") and "..." not in cand:
            _add(repos, cand)

    return git_root, repos[:15], hosts[:10], branches[:15]


def inspect_session_tail(path: Path, tail_bytes: int = 262144) -> Dict[str, Any]:
    """Fast tail-only inspection of a rollout JSONL to detect running/idle state and latest activity."""
    result: Dict[str, Any] = {
        "state": "idle",
        "last_event": "unknown",
        "last_timestamp": "",
        "current_activity": "",
        "last_final_preview": "",
        "latest_commit": "",
    }
    try:
        file_size = path.stat().st_size
    except OSError:
        return result

    def _scan_window(window_bytes: int) -> None:
        with path.open("rb") as fh:
            if window_bytes > 0 and file_size > window_bytes:
                fh.seek(file_size - window_bytes)
                fh.readline()  # discard partial first line
            raw = fh.read().decode("utf-8", errors="replace")

        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            ts = obj.get("timestamp")
            if isinstance(ts, str) and ts:
                result["last_timestamp"] = ts

            rtype = obj.get("type")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue

            if rtype == "event_msg":
                etype = payload.get("type")
                if etype == "task_started":
                    result["state"] = "running"
                    result["last_event"] = "task_started"
                    result["current_activity"] = "starting turn"
                elif etype == "task_complete":
                    result["state"] = "idle"
                    result["last_event"] = "task_complete"
                    result["current_activity"] = ""
                    last_msg = (payload.get("last_agent_message") or "").strip()
                    if last_msg:
                        one_line = " ".join(last_msg.split())
                        result["last_final_preview"] = one_line[:157] + "..." if len(one_line) > 160 else one_line
                elif etype == "turn_aborted":
                    result["state"] = "idle"
                    result["last_event"] = "turn_aborted"
                    result["current_activity"] = ""
            elif rtype == "response_item":
                ptype = payload.get("type")
                if ptype == "message":
                    role = payload.get("role")
                    if role == "user":
                        result["state"] = "running"
                        result["current_activity"] = "received user prompt"
                    elif role == "assistant":
                        txt = extract_text_blocks(payload.get("content"))
                        if payload.get("phase") == "final_answer" and txt:
                            one_line = " ".join(txt.split())
                            result["last_final_preview"] = one_line[:157] + "..." if len(one_line) > 160 else one_line
                            result["current_activity"] = "finalizing response"
                        elif txt:
                            result["current_activity"] = "writing commentary"
                elif ptype == "reasoning":
                    result["current_activity"] = "reasoning"
                elif ptype in ("custom_tool_call", "function_call"):
                    tname = payload.get("name") or ptype or "tool"
                    cat = classify_tool_call(tname, payload)
                    prev = extract_tool_cmd_preview(payload)
                    result["current_activity"] = f"{cat}: {prev}" if prev else cat
                elif ptype in ("custom_tool_call_output", "function_call_output"):
                    out_txt = _output_to_text(payload)
                    commits, _, _ = extract_git_artifacts_from_output("", out_txt)
                    if commits:
                        result["latest_commit"] = commits[-1]

    _scan_window(tail_bytes)
    if result["last_event"] == "unknown" and file_size > tail_bytes:
        _scan_window(2 * 1024 * 1024)
    return result


def parse_rollout(path: Path, codex_home: Path, collect_items: bool = True) -> Dict[str, Any]:
    """Single-pass rollout JSONL parser used for both indexing and transcript rendering."""
    sid = session_id_from_path(path)
    info: Dict[str, Any] = {
        "session_id": sid,
        "cwd": "",
        "timestamp": "",
        "last_timestamp": "",
        "source": "",
        "model": "",
        "turns": [],
        "text_chunks": [],
        "tool_cmds": [],
        "first_user_message": "",
    }
    turns: List[Dict[str, Any]] = info["turns"]
    current: Optional[Dict[str, Any]] = None
    seen_final: set = set()
    pending_calls: Dict[str, Tuple[str, str]] = {}

    def _new_turn(user_text: str = "") -> Dict[str, Any]:
        return {
            "turn_num": len(turns) + 1,
            "user_text": user_text,
            "items": [],
            "tool_counts": {},
            "semantic_counts": {},
            "modified_files": [],
            "failed_tools": [],
            "commits": [],
            "branches": [],
        }

    def _ensure_turn() -> Dict[str, Any]:
        nonlocal current
        if current is None:
            current = _new_turn()
            turns.append(current)
        return current

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if (
                '"session_meta"' not in line
                and '"turn_context"' not in line
                and '"response_item"' not in line
                and '"task_complete"' not in line
                and '"task_started"' not in line
                and '"turn_aborted"' not in line
            ):
                continue
            if '"type":"reasoning"' in line or '"type": "reasoning"' in line:
                continue
            if not collect_items and (
                '"type":"function_call_output"' in line
                or '"type": "function_call_output"' in line
                or '"type":"custom_tool_call_output"' in line
                or '"type": "custom_tool_call_output"' in line
            ):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts = obj.get("timestamp")
            if isinstance(ts, str) and ts:
                info["last_timestamp"] = ts

            rtype = obj.get("type")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue

            if rtype == "session_meta":
                info["session_id"] = payload.get("session_id") or payload.get("id") or sid
                info["cwd"] = payload.get("cwd") or ""
                info["timestamp"] = payload.get("timestamp") or obj.get("timestamp") or ""
                info["source"] = payload.get("source") or payload.get("originator") or ""
            elif rtype == "turn_context" and not info["model"]:
                info["model"] = payload.get("model") or ""
            elif rtype == "response_item":
                ptype = payload.get("type")
                if ptype == "message":
                    role = payload.get("role")
                    if role == "developer":
                        continue
                    raw_text = extract_text_blocks(payload.get("content"))
                    if role == "user":
                        clean = clean_user_text(raw_text, codex_home)
                        if not clean:
                            continue
                        seen_final.clear()
                        if not info["first_user_message"]:
                            info["first_user_message"] = clean[:200].replace("\n", " ")
                        info["text_chunks"].append(f"[User] {clean}")
                        current = _new_turn(clean)
                        turns.append(current)
                    elif role == "assistant" and raw_text:
                        phase = payload.get("phase") or ""
                        if phase == "final_answer":
                            seen_final.add(raw_text)
                            info["text_chunks"].append(f"[Final] {raw_text}")
                        else:
                            info["text_chunks"].append(f"[Assistant] {raw_text}")
                        if collect_items:
                            t = _ensure_turn()
                            if phase == "final_answer":
                                t["items"].append(("final", raw_text))
                                f_commits, f_branches = extract_git_artifacts_from_final(raw_text, t["commits"])
                                for c in f_commits:
                                    if c not in t["commits"]:
                                        t["commits"].append(c)
                                for b in f_branches:
                                    if b not in t["branches"]:
                                        t["branches"].append(b)
                            else:
                                t["items"].append(("commentary", (phase, raw_text)))

                elif ptype in ("custom_tool_call", "function_call"):
                    preview = extract_tool_cmd_preview(payload)
                    if len(info["tool_cmds"]) < 200:
                        info["tool_cmds"].append(preview)
                    if collect_items:
                        t = _ensure_turn()
                        tname = payload.get("name") or ptype or "tool"
                        cat = classify_tool_call(tname, payload)
                        t["tool_counts"][tname] = t["tool_counts"].get(tname, 0) + 1
                        t["semantic_counts"][cat] = t["semantic_counts"].get(cat, 0) + 1
                        call_id = payload.get("call_id")
                        if isinstance(call_id, str) and call_id:
                            pending_calls[call_id] = (cat, preview)
                        for mf in extract_modified_files(tname, payload):
                            if mf not in t["modified_files"]:
                                t["modified_files"].append(mf)
                        t["items"].append(("tool_call", payload))

                elif collect_items and ptype in ("custom_tool_call_output", "function_call_output"):
                    t = _ensure_turn()
                    call_id = payload.get("call_id")
                    out_text = _output_to_text(payload)
                    cat, preview = pending_calls.get(call_id, ("", "")) if isinstance(call_id, str) else ("", "")
                    err = detect_tool_error(payload, output_text=out_text)
                    if err and cat:
                        entry = f"{cat}: {preview} ({err})" if preview else f"{cat} ({err})"
                        if entry not in t["failed_tools"]:
                            t["failed_tools"].append(entry)
                    g_commits, g_files, g_branches = extract_git_artifacts_from_output(preview, out_text)
                    for c in g_commits:
                        if c not in t["commits"]:
                            t["commits"].append(c)
                    for mf in g_files:
                        if mf not in t["modified_files"]:
                            t["modified_files"].append(mf)
                    for b in g_branches:
                        if b not in t["branches"]:
                            t["branches"].append(b)
                    t["items"].append(("tool_output", payload))

            elif rtype == "event_msg" and payload.get("type") == "task_complete":
                last_msg = (payload.get("last_agent_message") or "").strip()
                if last_msg and last_msg not in seen_final:
                    seen_final.add(last_msg)
                    info["text_chunks"].append(f"[Final] {last_msg}")
                    if collect_items:
                        t = _ensure_turn()
                        t["items"].append(("final", last_msg))
                        f_commits, f_branches = extract_git_artifacts_from_final(last_msg, t["commits"])
                        for c in f_commits:
                            if c not in t["commits"]:
                                t["commits"].append(c)
                        for b in f_branches:
                            if b not in t["branches"]:
                                t["branches"].append(b)

    return info


def parse_file_for_index(
    path: Path, is_archived: bool, index: Dict[str, Dict[str, Any]], codex_home: Path
) -> Dict[str, Any]:
    """Extract normalized index record (metadata, facets, searchable text) from a rollout file."""
    stat = path.stat()
    try:
        parsed = parse_rollout(path, codex_home, collect_items=False)
    except OSError:
        parsed = {
            "session_id": session_id_from_path(path),
            "cwd": "",
            "timestamp": "",
            "last_timestamp": "",
            "source": "",
            "model": "",
            "turns": [],
            "text_chunks": [],
            "tool_cmds": [],
            "first_user_message": "",
        }

    sid = parsed["session_id"]
    idx_entry = index.get(sid, {})
    thread_name = (idx_entry.get("thread_name") or "") if idx_entry else ""
    idx_updated = (idx_entry.get("updated_at") or "") if idx_entry else ""
    mtime_iso = dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.timezone.utc).isoformat()
    updated_at = latest_iso_ts(idx_updated, parsed.get("last_timestamp") or "", parsed["timestamp"], mtime_iso)

    searchable_text = "\n".join(parsed["text_chunks"])
    git_root, repos, hosts, branches = extract_facets(
        parsed["cwd"], thread_name, searchable_text, parsed["tool_cmds"]
    )
    return {
        "session_id": sid,
        "file_path": str(path),
        "mtime": stat.st_mtime,
        "size": stat.st_size,
        "thread_name": thread_name,
        "cwd": parsed["cwd"],
        "git_root": git_root,
        "repos": repos,
        "hosts": hosts,
        "branches": branches,
        "timestamp": parsed["timestamp"],
        "updated_at": updated_at,
        "source": parsed["source"],
        "model": parsed["model"],
        "first_user_message": parsed["first_user_message"],
        "turn_count": len(parsed["turns"]),
        "is_archived": 1 if is_archived else 0,
        "searchable_text": searchable_text,
    }


def _format_tool_call(payload: Dict[str, Any]) -> str:
    name = payload.get("name") or payload.get("type") or "tool"
    raw_input = payload.get("input") if "input" in payload else payload.get("arguments")
    preview = " ".join(raw_input.split()) if isinstance(raw_input, str) else (
        json.dumps(raw_input, ensure_ascii=False) if raw_input is not None else ""
    )
    if len(preview) > 140:
        preview = preview[:137] + "..."
    return f"- `[tool:{name}]` {preview}" if preview else f"- `[tool:{name}]`"


def _format_tool_output(payload: Dict[str, Any], limit: int = 500) -> str:
    output = payload.get("output")
    if isinstance(output, list):
        text = extract_text_blocks(output)
    elif isinstance(output, str):
        text = output.strip()
    else:
        text = json.dumps(output, ensure_ascii=False) if output is not None else ""
    if not text:
        return ""
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return f"  - Output: `{text.replace(chr(10), ' ')}`"


def _format_semantic_tools(turn: Dict[str, Any]) -> str:
    sem = turn.get("semantic_counts") or turn.get("tool_counts") or {}
    visible = [(k, v) for k, v in sem.items() if k not in ("wait", "scaffold")]
    parts: List[str] = []
    if visible:
        parts.append(", ".join(f"{k} ×{v}" for k, v in sorted(visible, key=lambda x: -x[1])))
    if turn.get("modified_files"):
        shown = ", ".join(turn["modified_files"][:8])
        extra = f" (+{len(turn['modified_files']) - 8} more)" if len(turn["modified_files"]) > 8 else ""
        parts.append(f"modified: {shown}{extra}")
    if turn.get("failed_tools"):
        parts.append(f"errors: {len(turn['failed_tools'])}")
    return " | ".join(parts)


def render_turn(
    turn: Dict[str, Any],
    detail_level: str,
    include_tools: bool,
    compact: bool = False,
    output_format: str = "ai",
) -> str:
    """Render a single turn into AI-friendly XML+Markdown or plain Markdown."""
    eff_level = "summary" if compact else detail_level

    if output_format == "markdown":
        parts: List[str] = [
            f"## Turn {turn['turn_num']} — User\n\n{turn['user_text']}\n"
            if turn["user_text"] else f"## Turn {turn['turn_num']}\n"
        ]
        for kind, data in turn["items"]:
            if kind == "final":
                parts.append(f"### Assistant (Final)\n\n{data}\n")
            elif kind == "commentary" and eff_level != "summary":
                phase, text = data
                parts.append(f"### {'Assistant (' + phase + ')' if phase else 'Assistant'}\n\n{text}\n")
            elif kind == "tool_call" and eff_level == "full":
                parts.append(_format_tool_call(data))
            elif kind == "tool_output" and eff_level == "full":
                out_line = _format_tool_output(data)
                if out_line:
                    parts.append(out_line)
        if eff_level == "conversation" and include_tools:
            tool_str = _format_semantic_tools(turn)
            if tool_str:
                parts.append(f"- **[Tools]** {tool_str}\n")
        return "\n".join(parts).strip() + "\n"

    lines: List[str] = [f'<turn n="{turn["turn_num"]}">']
    if turn["user_text"]:
        lines.extend(["<user>", safe_xml_body(turn["user_text"]), "</user>"])

    work_blocks, final_blocks, full_tools = [], [], []
    for kind, data in turn["items"]:
        if kind == "final":
            final_blocks.append(safe_xml_body(data))
        elif kind == "commentary" and eff_level != "summary":
            work_blocks.append(safe_xml_body(data[1]))
        elif kind == "tool_call" and eff_level == "full":
            full_tools.append(safe_xml_body(_format_tool_call(data)))
        elif kind == "tool_output" and eff_level == "full":
            out_line = _format_tool_output(data)
            if out_line:
                full_tools.append(safe_xml_body(out_line))

    if work_blocks:
        lines.extend(["<work>", "\n\n".join(work_blocks), "</work>"])
    if eff_level == "conversation" and include_tools:
        tool_str = _format_semantic_tools(turn)
        if tool_str:
            lines.append(f"<tools>{safe_xml_body(tool_str)}</tools>")
    elif eff_level == "full" and full_tools:
        lines.extend(["<tools>", *full_tools, "</tools>"])
    if final_blocks:
        lines.extend(["<final>", "\n\n".join(final_blocks), "</final>"])
    lines.append("</turn>")
    return "\n".join(lines) + "\n"


def fit_turns_to_budget(
    turns: List[Dict[str, Any]],
    detail_level: str,
    include_tools: bool,
    budget: int,
    output_format: str = "ai",
) -> Tuple[str, str]:
    """Render turns within character budget using Head+Tail preservation."""
    rendered_full = [render_turn(t, detail_level, include_tools, False, output_format) for t in turns]
    joined = "\n".join(rendered_full).strip()
    if budget <= 0 or len(joined) <= budget:
        return joined, ""

    def _note(msg: str) -> str:
        return f"\n<note>{msg}</note>" if output_format == "ai" else f"\n\n---\n_{msg}_"

    if len(turns) > 5 and detail_level != "summary":
        tail_keep = min(4, len(turns) - 1)
        pass1 = [
            render_turn(t, detail_level, include_tools, not (i == 0 or i >= len(turns) - tail_keep), output_format)
            for i, t in enumerate(turns)
        ]
        joined1 = "\n".join(pass1).strip()
        if len(joined1) <= budget:
            return joined1, _note(
                f"Middle turns 2..{len(turns) - tail_keep} were compacted to user+final "
                f"to fit max_chars={budget}. Use turn_start/turn_end to inspect specific turns."
            )

    if len(turns) >= 2:
        head = render_turn(turns[0], detail_level, include_tools, True, output_format)
        tail_parts: List[str] = []
        used, first_kept = len(head) + 250, len(turns)
        for idx in range(len(turns) - 1, 0, -1):
            piece = render_turn(turns[idx], detail_level, include_tools, detail_level == "summary", output_format)
            if used + len(piece) > budget and not tail_parts:
                piece = render_turn(turns[idx], "summary", False, True, output_format)
            if used + len(piece) > budget and tail_parts:
                break
            tail_parts.append(piece)
            used += len(piece) + 1
            first_kept = idx
        tail_parts.reverse()
        if first_kept > 1 and turns[first_kept - 1]["turn_num"] >= turns[1]["turn_num"]:
            gap_msg = (
                f"Middle turns {turns[1]['turn_num']}..{turns[first_kept - 1]['turn_num']} omitted to fit "
                f"max_chars={budget}. Use turn_start/turn_end to read those turns."
            )
            gap = f"\n<note>{gap_msg}</note>\n\n" if output_format == "ai" else f"\n---\n_{gap_msg}_\n---\n\n"
            combined = head + gap + "\n".join(tail_parts)
        else:
            combined = head + "\n" + "\n".join(tail_parts)
        if len(combined) <= budget:
            return combined.strip(), ""
        keep = max(1000, budget - 160)
        return combined[:keep] + _note(f"Truncated to {budget} chars; use last_turns or turn_start/turn_end."), ""

    keep = max(1000, budget - 140)
    return joined[:keep] + _note(f"Truncated to {budget} chars out of {len(joined)} total chars."), ""


def render_session_transcript(
    all_turns: List[Dict[str, Any]],
    selected: List[Dict[str, Any]],
    meta: Dict[str, Any],
    detail_level: str = "conversation",
    include_tools: bool = True,
    max_chars: int = 60000,
    output_format: str = "ai",
    incremental_note: str = "",
    prior_digest: Optional[Dict[str, Any]] = None,
) -> str:
    """Render selected turns and session metadata into AI-optimized XML+YAML or Markdown."""
    is_sliced = bool(selected) and len(selected) < len(all_turns)
    scope_turns = selected if is_sliced else all_turns

    scoped_tools: Dict[str, int] = {}
    scoped_files: List[str] = []
    scoped_errors: List[str] = []
    scoped_commits: List[str] = []
    scoped_branches: List[str] = []
    for t in scope_turns:
        for k, v in (t.get("semantic_counts") or t["tool_counts"]).items():
            scoped_tools[k] = scoped_tools.get(k, 0) + v
        for mf in t["modified_files"]:
            if mf not in scoped_files:
                scoped_files.append(mf)
        for ft in t.get("failed_tools", []):
            if ft not in scoped_errors:
                scoped_errors.append(ft)
        for c in t.get("commits", []):
            if c not in scoped_commits:
                scoped_commits.append(c)
        for b in t.get("branches", []):
            if b not in scoped_branches:
                scoped_branches.append(b)

    total_errors_all = (
        len({ft for t in all_turns for ft in t.get("failed_tools", [])})
        if is_sliced
        else len(scoped_errors)
    )
    if is_sliced:
        first_n, last_n = selected[0]["turn_num"], selected[-1]["turn_num"]
        scope_label = f"turn {first_n}" if first_n == last_n else f"turns {first_n}..{last_n}"
    else:
        scope_label = ""

    local_updated = format_local_ts(meta.get("updated_at") or "")
    if output_format == "markdown":
        header_lines = [
            f"# Codex Session: {meta.get('thread_name') or meta.get('session_id')}",
            f"- **Session ID**: `{meta.get('session_id')}`",
            f"- **Updated At**: `{local_updated}` (`{meta.get('updated_at')}`)",
            f"- **Workspace (cwd)**: `{meta.get('cwd') or 'unknown'}`",
            f"- **Model**: `{meta.get('model') or 'unknown'}` | **Source**: `{meta.get('source') or 'unknown'}`",
            f"- **Turns**: `{len(selected)}/{len(all_turns)}` shown" + (f" (meta scoped to {scope_label})" if scope_label else ""),
        ]
        if scoped_branches:
            header_lines.append("- **Branches**: " + ", ".join(f"`{b}`" for b in scoped_branches[:10]))
        if scoped_commits:
            header_lines.append("- **Commits**: " + "; ".join(f"`{c}`" for c in scoped_commits[-10:]))
        if scoped_tools:
            header_lines.append("- **Tool Activity**: " + ", ".join(f"`{k}` ×{v}" for k, v in sorted(scoped_tools.items(), key=lambda x: -x[1])))
        if scoped_files:
            files_md = ", ".join(f"`{f}`" for f in scoped_files[:20]) + (f" (+{len(scoped_files) - 20} more)" if len(scoped_files) > 20 else "")
            header_lines.append(f"- **Modified Files**: {files_md}")
        if scoped_errors:
            header_lines.append("- **Failed Tools**: " + "; ".join(f"`{e}`" for e in scoped_errors[:10]))
        header_lines.extend(["", "---", ""])
        header = "\n".join(header_lines)
        if not selected:
            return header + "_(No matching turns found in this session file.)_"
        budget = max(1500, max_chars - len(header)) if max_chars > 0 else 0
        body, note = fit_turns_to_budget(selected, detail_level, include_tools, budget, "markdown")
        return header + body + note

    meta_lines = [
        f'<codex_session id="{meta.get("session_id")}">',
        "<meta>",
        f"title: {yaml_scalar(meta.get('thread_name') or meta.get('session_id'))}",
        f"updated_at: {yaml_scalar(local_updated)}",
        f"cwd: {yaml_scalar(meta.get('cwd') or 'unknown')}",
        f"model: {yaml_scalar(meta.get('model') or 'unknown')}",
        f"source: {yaml_scalar(meta.get('source') or 'unknown')}",
        f"turns_shown: {len(selected)}/{len(all_turns)}",
    ]
    if scope_label:
        meta_lines.append(f"meta_scope: {yaml_scalar(scope_label)}")
    if incremental_note:
        meta_lines.append(incremental_note)
    if scoped_branches:
        meta_lines.append("branches:")
        meta_lines.extend(f"  - {yaml_scalar(b)}" for b in scoped_branches[:10])
    if scoped_commits:
        meta_lines.append("commits:")
        recent_commits = scoped_commits[-10:]
        meta_lines.extend(f"  - {yaml_scalar(c)}" for c in recent_commits)
        if len(scoped_commits) > 10:
            meta_lines.append(f'  - "... +{len(scoped_commits) - 10} earlier"')
    if scoped_tools:
        meta_lines.append("tool_activity:")
        meta_lines.extend(f"  {k}: {v}" for k, v in sorted(scoped_tools.items(), key=lambda x: -x[1]))
    if scoped_files:
        meta_lines.append("modified_files:")
        meta_lines.extend(f"  - {yaml_scalar(f)}" for f in scoped_files[:30])
        if len(scoped_files) > 30:
            meta_lines.append(f'  - "... +{len(scoped_files) - 30} more"')
    if scoped_errors:
        meta_lines.append("failed_tools:")
        meta_lines.extend(f"  - {yaml_scalar(ft)}" for ft in scoped_errors[:10])
        if len(scoped_errors) > 10:
            meta_lines.append(f'  - "... +{len(scoped_errors) - 10} more"')
    elif is_sliced and total_errors_all > 0:
        meta_lines.append("failed_tools: []")
    if is_sliced and total_errors_all > len(scoped_errors):
        meta_lines.append(f"total_failed_tools_all_turns: {total_errors_all}")
    meta_lines.append("</meta>")
    if prior_digest:
        cov = int(prior_digest.get("turn_count_at_digest") or 0)
        meta_lines.extend([f'<prior_digest covered_turns="1..{cov}">', safe_xml_body(prior_digest.get("summary") or "")])
        if prior_digest.get("key_decisions"):
            meta_lines.append(f"decisions: {safe_xml_body(prior_digest['key_decisions'])}")
        if prior_digest.get("modified_files"):
            meta_lines.append(f"modified: {safe_xml_body(prior_digest['modified_files'])}")
        meta_lines.append("</prior_digest>")
    meta_lines.append("<turns>")
    header = "\n".join(meta_lines) + "\n"
    footer = "\n</turns>\n</codex_session>"

    if not selected:
        return header + "<note>No matching turns found in this session file.</note>" + footer

    budget = max(1500, max_chars - len(header) - len(footer)) if max_chars > 0 else 0
    body, note = fit_turns_to_budget(selected, detail_level, include_tools, budget, "ai")
    return header + body + note + footer

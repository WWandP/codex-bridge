---
name: codex-work-summary
description: >-
  Retrieve and summarize OpenAI Codex conversations via the codex-bridge MCP
  server, verify implementation details against actual code/git state when needed,
  save concise session digests to SQLite, and produce recaps, weekly reports, or
  technical documentation.
---

# Codex Work Summary & Dual-Agent Workflow

Follow this workflow to turn Codex session history into accurate summaries, reports, or handoffs.

## 1. Locate & Read Codex Session(s) (`codex-bridge` MCP)

1. **Resolve the target session(s)**:
   - Latest session: call `read_codex_session(session_id="latest", detail_level="conversation")`.
   - Topic/repo/host/keyword: call `search_codex_sessions(query=..., repo_filter=..., host_filter=..., days=...)`.
   - Weekly/monthly report: call `get_session_digests(days=..., repo_filter=..., host_filter=...)` first (and `only_missing=true` to see which sessions still need digests), or `list_facets`.
   - Ambiguous request: call `list_codex_sessions(limit=10)` and confirm with the user.
2. **Read incrementally & efficiently**:
   - Check running/idle state cheaply first when tracking an active Codex session: call `get_session_status(session_id=...)` (optionally with `wait_seconds` up to 60) to inspect `state`, `turns_total`, `last_updated_at`, `current_activity`, `latest_commit`, and `has_unread`.
   - Inspect `<meta>` first: `cwd`, `updated_at`, `branches`, `commits`, `modified_files`, `failed_tools`, and `tool_activity` (automatically scoped to the requested turn slice).
   - **Follow-ups without re-reading**: If you already read this Codex session earlier in the current conversation (or a `session_digest` exists), call `read_codex_session(session_id=..., only_new=True)` (or `since_turn=...`) to fetch ONLY new turns/replies.
   - If middle turns were compacted, use `search_in_session` to jump to relevant turn numbers, then call `read_codex_session` with `turn_start`/`turn_end` or `last_turns`.

## 2. Verify Code & Ground Facts When Needed

- Prefer `<final>` turns and actual files/git state on disk over earlier `<work>` hypotheses.
- Distinguish code-verified facts from details taken only from the transcript.

## 3. Persist Digest & Handoff Back to Codex

- After summarizing a substantive session, call `save_session_digest` (`summary`, `key_decisions`, `modified_files`, `pitfalls`) so future searches and reports stay instant.
- If the user asks to send a plan back into a Codex session, format a crisp handoff prompt and call `handoff_to_codex` (never call it unless explicitly requested). Pass `auto_resume=True` when the user wants Codex to start running automatically, then use `get_session_status` to check progress.

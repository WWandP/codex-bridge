# codex-bridge

Zero-dependency MCP server & CLI to search, incrementally read, monitor, and hand off local OpenAI Codex sessions across AI agents.

> 零三方 Python 依赖的本地 MCP 服务与 CLI 工具，让其他 Coding Agent（Antigravity / Claude Code / Cursor / Windsurf 等）高效检索、增量读取、监控状态、总结归档并向本地 OpenAI Codex 会话交接任务。

---

## Why This Exists

When running a **dual-agent workflow** (e.g., using one agent for architecture review, research, or documentation while Codex executes code edits and remote SSH runs):

- Raw Codex rollout JSONL files (`~/.codex/sessions/**/*.jsonl`) are noisy and can easily grow to **20–50 MB**.
- Re-reading the whole transcript on every follow-up wastes massive context tokens.
- You constantly switch windows to check whether Codex finished or to paste decisions back.

`codex-bridge` solves this with:
- **Zero third-party dependencies** — pure Python stdlib (`sqlite3` + FTS5 trigram).
- **Token-efficient output** — TOON tables for lists/search, XML+YAML+Markdown transcripts, semantic tool folding, and Head+Tail budget compaction (`max_chars`).
- **Two-level incremental reading (`only_new=true`)** — tracks per-session read watermarks in memory (down to mid-turn replies) and falls back to saved SQLite digests (`<prior_digest>`) across restarts.
- **Scoped `<meta>`** — sliced/incremental reads scope `tool_activity`, `modified_files`, `commits`, `branches`, and `failed_tools` to the requested turns.
- **Remote SSH git artifact extraction** — automatically extracts `branches`, `commits`, and `modified_files` from `git commit` / `git diff` / `git status` outputs (including JSON-wrapped `js_repl` outputs).
- **Ultra-lightweight status check (`get_session_status`)** — reads only the tail of the rollout JSONL to report `running`/`idle`, `turns_total`, `last_updated_at`, `current_activity`, `latest_commit`, with optional short polling (`wait_seconds`).
- **Handoff back to Codex (`handoff_to_codex`)** — sends instructions back via `codex queue` (optional `--resume`) and cross-platform clipboard (`pbcopy` / `wl-copy` / `xclip` / `xsel` / `clip`).

---

## Quick Start

### Option A: Run directly with Python 3.9+ (zero install)

```bash
git clone https://github.com/WWandP/codex-bridge.git
cd codex-bridge
python3 codex_sessions_mcp.py --status
```

### Option B: Install as a CLI package

```bash
pip install -e .
# or: pipx install .
codex-bridge --status
```

---

## Register as an MCP Server

### Antigravity (`agy`)

```bash
agy mcp add codex-bridge /usr/bin/python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

### Claude Code

```bash
claude mcp add codex-bridge -- python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

### Generic `mcp_config.json` (Cursor / Windsurf / Claude Desktop)

```json
{
  "mcpServers": {
    "codex-bridge": {
      "command": "python3",
      "args": ["/path/to/codex-bridge/codex_sessions_mcp.py"]
    }
  }
}
```

---

## MCP Tools (9)

| Tool | Purpose |
| --- | --- |
| `list_codex_sessions` | List recent Codex sessions with `repo_filter`, `host_filter`, `cwd_filter`, `days` |
| `search_codex_sessions` | Full-text FTS5 trigram search + optional domain synonym expansion |
| `read_codex_session` | Clean, budget-compacted transcript (`summary`/`conversation`/`full`, `only_new`, `since_turn`, `last_turns`, `turn_start..turn_end`) |
| `search_in_session` | Locate matching turn numbers & snippets inside a single long session |
| `get_session_status` | Fast tail-only check: `running`/`idle`, `turns_total`, `last_updated_at`, `current_activity`, `latest_commit`, optional `wait_seconds` |
| `list_facets` | Aggregated repos, SSH hosts, branches, cwds, models, date range, digest coverage |
| `save_session_digest` | Save structured digest (`summary`, `key_decisions`, `modified_files`, `pitfalls`) to SQLite |
| `get_session_digests` | Query saved digests for reports, or find missing/stale digests (`only_missing=true`) |
| `handoff_to_codex` | Send a prompt back to a Codex thread via `codex queue` (optional `auto_resume=true`) and/or system clipboard |

---

## CLI Usage

```bash
# Show indexed sessions, facets, and digest coverage
python3 codex_sessions_mcp.py --status

# Lightweight running/idle status for the latest session
python3 codex_sessions_mcp.py --session-status latest

# List recent 10 sessions / search / read last 3 turns
python3 codex_sessions_mcp.py --list 10
python3 codex_sessions_mcp.py --search "cache bug"
python3 codex_sessions_mcp.py --read latest --last-turns 3

# Export a clean Markdown transcript to a file
python3 codex_sessions_mcp.py --read latest --export session_recap.md
```

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `CODEX_HOME` | `~/.codex` | Path to local Codex data directory |
| `CODEX_SESSIONS_DB` | `~/.cache/codex-bridge/codex_sessions_index.sqlite` | Path to local SQLite index |
| `CODEX_SYNONYMS_FILE` | `./synonyms.json` | Optional custom synonym map (see `synonyms.example.json`) |

---

## Optional Agent Skill

See [`examples/skill/SKILL.md`](examples/skill/SKILL.md) for a ready-to-use agent skill prompt that teaches your assistant how to use `get_session_status`, `read_codex_session(only_new=True)`, code verification, digests, and `handoff_to_codex`.

---

## Development & Tests

```bash
python3 tests/test_codex_sessions_mcp.py
```

## License

MIT

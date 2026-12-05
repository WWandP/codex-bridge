<div align="center">

# codex-bridge

**Zero-dependency MCP server & CLI to search, incrementally read, monitor, and hand off local OpenAI Codex sessions across AI agents.**

[![CI](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero-10B981.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366F1.svg)](LICENSE)

**English** | [简体中文](README_CN.md)

</div>

---

<p align="center">
  <img src="docs/images/hero_comic.jpg" alt="Codex is great at coding, terrible at talking — codex-bridge + AGY translates it for you" width="100%" />
</p>

## Why `codex-bridge`?

Let's be honest about **OpenAI Codex**:

- **It's a beast at getting work done** — grinding through nasty builds, debugging over remote SSH, and running 40-turn optimization loops without complaining.
- **Its communication is painfully defensive** — even when it nailed the fix, Codex loves burying the lead under layers of cautious hedging (*"Note that this does not necessarily mean..."*, *"This should not be interpreted as a guarantee..."*, *"Without full end-to-end verification, we cannot conclude..."*) — plus **30–50 MB** of raw JSONL shell dumps. Reading it yourself is exhausting, and feeding raw logs into another agent blows up your context window.

**The fix: pair your hardworking-but-defensive Codex with a straight-talking hub agent.**

Use **Antigravity (AGY)**, **Claude Code**, or **Cursor** as your calm **translator, reviewer, and relay hub** — stripping away the defensive disclaimers and log noise so you get crisp conclusions, verified diffs, and clear next steps, while **Codex** keeps doing the heavy lifting in the background. `codex-bridge` sits cleanly in the middle with zero external dependencies:

| Pain Point with Raw Codex Logs | How `codex-bridge` Solves It |
| --- | --- |
| 30 MB JSONL full of noisy shell outputs & boilerplate | Strips system wrappers, folds tools semantically, Head+Tail compacts to `<60 KB` clean XML+YAML |
| Re-reading full history on every follow-up wastes tokens | **Two-level incremental cursor (`only_new=true`)** — tracks mid-turn watermarks in memory + `<prior_digest>` across restarts |
| Old Turn 1–3 errors pollute the header when checking Turn 22 | **Scoped `<meta>`** — sliced/incremental reads filter `tool_activity`, `modified_files`, `commits`, and `failed_tools` to only the requested turns |
| Remote SSH commits & changed files are buried in tool dumps | Auto-unwraps `js_repl`/shell outputs to extract `branches`, `commits`, and `modified_files` |
| Constantly switching windows to see if Codex finished | **`get_session_status`** reads only the JSONL tail to report `running`/`idle`, `turns_total`, `current_activity`, `latest_commit` (with optional `wait_seconds`) |
| Copy-pasting decisions back to Codex manually | **`handoff_to_codex`** dispatches crisp instructions via `codex queue` (optional `auto_resume=true`) and cross-platform clipboard |

---

## Dual-Agent Loop in Action

<details>
<summary>View full technical architecture diagram</summary>
<p align="center">
  <img src="docs/images/architecture.svg" alt="codex-bridge Technical Architecture" width="100%" />
</p>
</details>

```mermaid
sequenceDiagram
    actor You
    participant Hub as Hub Agent (AGY / Claude / Cursor)
    participant Bridge as codex-bridge (MCP)
    participant Codex as OpenAI Codex (Local / SSH)

    You->>Hub: "Check how Codex's optimization run is going"
    Hub->>Bridge: get_session_status(session_id="latest")
    Bridge-->>Hub: state: idle, turns: 24, latest_commit: 0b13c03c
    Hub->>Bridge: read_codex_session(only_new=true)
    Bridge-->>Hub: Scoped <meta> (commits, files, errors) + new turns only
    Hub-->>You: Concise 5-line recap + verified trade-offs
    You->>Hub: "Looks good. Tell Codex to run the next ablation."
    Hub->>Bridge: handoff_to_codex(message=..., auto_resume=true)
    Bridge->>Codex: codex queue --thread <id> --resume
    Hub->>Bridge: save_session_digest(...)
```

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
| `list_codex_sessions` | List recent Codex sessions in compact TOON format (`repo_filter`, `host_filter`, `cwd_filter`, `days`) |
| `search_codex_sessions` | SQLite FTS5 trigram search + optional domain synonym expansion |
| `read_codex_session` | Cleaned, budget-compacted transcript (`summary`/`conversation`/`full`, `only_new`, `since_turn`, `last_turns`, `turn_start..turn_end`) |
| `search_in_session` | Jump to matching turn numbers & snippets inside a single long session |
| `get_session_status` | Ultra-lightweight tail check: `running`/`idle`, `turns_total`, `last_updated_at`, `current_activity`, `latest_commit`, optional `wait_seconds` |
| `list_facets` | Aggregated repos, SSH hosts, branches, cwds, models, date range, and digest coverage |
| `save_session_digest` | Persist structured digest (`summary`, `key_decisions`, `modified_files`, `pitfalls`) in SQLite |
| `get_session_digests` | Query saved digests for reports, or list missing/stale digests (`only_missing=true`) |
| `handoff_to_codex` | Send instructions back to a Codex thread via `codex queue` (optional `auto_resume=true`) and/or system clipboard |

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

## Ready-to-Use Agent Skill

See [`examples/skill/SKILL.md`](examples/skill/SKILL.md) for a drop-in skill prompt that teaches your hub agent how to combine `get_session_status`, `read_codex_session(only_new=True)`, code verification, digests, and `handoff_to_codex`.

---

## Development & Tests

```bash
python3 tests/test_codex_sessions_mcp.py
```

## License

MIT © [WWandP](https://github.com/WWandP)

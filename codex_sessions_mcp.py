#!/usr/bin/env python3
"""Entrypoint for codex-sessions MCP stdio server and convenience CLI."""

from __future__ import annotations

import argparse
from pathlib import Path

from codex_mcp.config import Settings
from codex_mcp.server import CodexMcpServer


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Codex Sessions MCP Server & CLI (runs MCP stdio server when no action flag is given)."
    )
    parser.add_argument("--status", action="store_true", help="Show indexed sessions, facets, and digest coverage.")
    parser.add_argument("--list", nargs="?", const=10, type=int, metavar="N", help="List recent N Codex sessions (default 10).")
    parser.add_argument("--search", type=str, metavar="QUERY", help="Search Codex sessions via FTS5 + synonyms.")
    parser.add_argument("--read", nargs="?", const="latest", metavar="ID", help="Read cleaned transcript for session ID or 'latest'.")
    parser.add_argument("--session-status", nargs="?", const="latest", metavar="ID", help="Show lightweight running/idle status for session ID or 'latest'.")
    parser.add_argument("--last-turns", type=int, metavar="N", help="With --read/--export, show only the last N turns.")
    parser.add_argument("--markdown", action="store_true", help="With --read, render plain Markdown instead of XML+YAML.")
    parser.add_argument("--export", type=str, metavar="OUT.md", help="Export cleaned Markdown transcript to a file (use --read ID to pick a session, default 'latest').")
    return parser


def main() -> int:
    args, _ = build_arg_parser().parse_known_args()
    settings = Settings.from_env(Path(__file__).resolve().parent)
    server = CodexMcpServer(settings)

    if args.status:
        print(server.list_facets({}))
        return 0
    if args.list is not None:
        print(server.list_codex_sessions({"limit": args.list}))
        return 0
    if args.search:
        print(server.search_codex_sessions({"query": args.search}))
        return 0
    if args.session_status is not None:
        print(server.get_session_status({"session_id": args.session_status}))
        return 0
    if args.export:
        target_sid = args.read if args.read is not None else "latest"
        md = server.read_codex_session(
            {
                "session_id": target_sid,
                "last_turns": args.last_turns,
                "output_format": "markdown",
                "max_chars": 0,
            }
        )
        out_path = Path(args.export).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        print(f"Exported session `{target_sid}` to {out_path}")
        return 0
    if args.read is not None:
        print(
            server.read_codex_session(
                {
                    "session_id": args.read,
                    "last_turns": args.last_turns,
                    "output_format": "markdown" if args.markdown else "ai",
                }
            )
        )
        return 0
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())

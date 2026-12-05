#!/usr/bin/env python3
"""Regression test suite for codex-sessions-mcp."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

PKG_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = PKG_ROOT / "codex_sessions_mcp.py"
sys.path.insert(0, str(PKG_ROOT))

from codex_mcp.config import Settings
from codex_mcp.server import CodexMcpServer


def build_fixture(root: Path) -> tuple[str, Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    sid = "01a234ce-3add-7793-b651-98ea4aba616c"
    (root / "session_index.jsonl").write_text(
        json.dumps(
            {
                "id": sid,
                "thread_name": "Refactor cache layer",
                "updated_at": "2026-12-02T03:33:08Z",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    syn_file = root / "synonyms.json"
    syn_file.write_text(
        json.dumps({"kv": ["cache", "buffer"], "quant": ["fp8", "float8"]}, ensure_ascii=False),
        encoding="utf-8",
    )

    att_dir = root / "attachments" / "demo"
    att_dir.mkdir(parents=True)
    att_file = att_dir / "pasted-text-1.txt"
    att_file.write_text("ATTACHED_TRACEBACK: AssertionError in cache_pool", encoding="utf-8")

    day_dir = root / "sessions" / "2026" / "12" / "02"
    day_dir.mkdir(parents=True)
    rollout = day_dir / f"rollout-2026-12-02T11-31-00-{sid}.jsonl"
    records = [
        {
            "type": "session_meta",
            "payload": {
                "session_id": sid,
                "cwd": "/tmp/my-repo",
                "timestamp": "2026-12-02T03:31:00Z",
                "source": "vscode",
            },
        },
        {"type": "turn_context", "payload": {"model": "gpt-5-codex"}},
        {
            "type": "response_item",
            "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "You are Codex system prompt"}]},
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "<environment_context>\n<cwd>/tmp/my-repo</cwd>\n</environment_context>\n<recommended_plugins>noise</recommended_plugins>"}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": (
                            "Run ssh devbox-01 to refactor ~/demo-repo on feat/cache-pool branch and document the cache\n\n"
                            f"Referenced pasted text files:\n- pasted text file: {att_file}. Read this file before continuing"
                        ),
                    }
                ],
            },
        },
        {
            "type": "response_item",
            "payload": {"type": "message", "role": "assistant", "phase": "commentary", "content": [{"type": "output_text", "text": "Inspecting source tree first"}]},
        },
        {
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "name": "exec",
                "input": "ls src/\ntools.apply_patch(`*** Begin Patch\n*** Update File: src/cache_pool.py\n@@\n-a=1\n+a=2\n*** End Patch`)",
            },
        },
        {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "call_test_fail", "name": "exec", "input": "pytest tests/"}},
        {"type": "response_item", "payload": {"type": "function_call", "call_id": "call_wait_1", "name": "wait", "arguments": '{"cell_id":"1"}'}},
        {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "call_test_fail", "output": [{"type": "output_text", "text": "HUGE_NOISY_OUTPUT\nExit code: 1"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "Completed cache_pool refactor and verified unit tests."}]}},
        {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "Completed cache_pool refactor and verified unit tests."}},
    ]
    rollout.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return sid, rollout, syn_file


def run_rpc(codex_home: Path, db_path: Path, syn_file: Path, requests: list) -> list:
    env = dict(
        os.environ,
        CODEX_HOME=str(codex_home),
        CODEX_SESSIONS_DB=str(db_path),
        CODEX_SYNONYMS_FILE=str(syn_file),
    )
    stdin_data = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
    proc = subprocess.run([sys.executable, str(SERVER_SCRIPT)], input=stdin_data, text=True, capture_output=True, env=env, check=True)
    assert proc.stderr == "", f"Unexpected stderr: {proc.stderr}"
    return [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]


def run_cli(codex_home: Path, db_path: Path, syn_file: Path, *cli_args: str) -> str:
    env = dict(
        os.environ,
        CODEX_HOME=str(codex_home),
        CODEX_SESSIONS_DB=str(db_path),
        CODEX_SYNONYMS_FILE=str(syn_file),
    )
    proc = subprocess.run([sys.executable, str(SERVER_SCRIPT), *cli_args], text=True, capture_output=True, env=env, check=True)
    return proc.stdout


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        codex_home = root / "codex_home"
        db_path = root / "index.sqlite"
        sid, rollout, syn_file = build_fixture(codex_home)

        responses = run_rpc(
            codex_home,
            db_path,
            syn_file,
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_codex_sessions", "arguments": {"cwd_filter": "my-repo"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_codex_sessions", "arguments": {"query": "cache_pool refactor"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "read_codex_session", "arguments": {"session_id": "latest", "detail_level": "conversation"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "read_codex_session", "arguments": {"session_id": sid[:8], "detail_level": "summary"}}},
            ],
        )
        assert len(responses) == 6
        assert [t["name"] for t in responses[1]["result"]["tools"]] == [
            "list_codex_sessions",
            "search_codex_sessions",
            "read_codex_session",
            "search_in_session",
            "list_facets",
            "save_session_digest",
            "get_session_digests",
            "get_session_status",
            "handoff_to_codex",
        ]

        list_text = responses[2]["result"]["content"][0]["text"]
        assert "sessions[1]{session_id,updated_at,turns,model,repos,hosts,cwd,title,first_prompt}:" in list_text
        assert "demo-repo" in list_text and "devbox-01" in list_text
        assert "Refactor cache layer" in responses[3]["result"]["content"][0]["text"]

        conv_text = responses[4]["result"]["content"][0]["text"]
        assert f'<codex_session id="{sid}">' in conv_text
        assert "modified_files:" in conv_text and "src/cache_pool.py" in conv_text
        assert "failed_tools:" in conv_text and "test: pytest tests/ (exit 1)" in conv_text
        assert "ATTACHED_TRACEBACK: AssertionError in cache_pool" in conv_text
        assert "You are Codex system prompt" not in conv_text
        assert "<environment_context>" not in conv_text
        assert "<recommended_plugins>" not in conv_text
        assert "HUGE_NOISY_OUTPUT" not in conv_text
        assert "<tools>edit ×1, test ×1 | modified: src/cache_pool.py | errors: 1</tools>" in conv_text
        assert conv_text.count("Completed cache_pool refactor and verified unit tests.") == 1

        sum_text = responses[5]["result"]["content"][0]["text"]
        assert "Inspecting source tree first" not in sum_text and "Completed cache_pool refactor and verified unit tests." in sum_text

        # Test CLI convenience flags including --export
        assert "total_sessions: 1" in run_cli(codex_home, db_path, syn_file, "--status")
        assert "sessions[1]{" in run_cli(codex_home, db_path, syn_file, "--list", "5")
        assert "matches[1]{" in run_cli(codex_home, db_path, syn_file, "--search", "cache_pool")
        assert "## Turn 1 — User" in run_cli(codex_home, db_path, syn_file, "--read", "latest", "--markdown")
        export_md = root / "exported.md"
        assert "Exported session" in run_cli(codex_home, db_path, syn_file, "--read", "latest", "--export", str(export_md))
        assert export_md.is_file() and "## Turn 1 — User" in export_md.read_text(encoding="utf-8")

        # Incremental sync & multi-turn slicing + Head+Tail compaction
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Also add CACHE_SYNC docs"}]}}, ensure_ascii=False) + "\n")
            for k in range(3, 9):
                fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": f"Turn {k} request " + ("x" * 200)}]}}, ensure_ascii=False) + "\n")
                fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "commentary", "content": [{"type": "output_text", "text": f"Turn {k} notes " + ("y" * 250)}]}}, ensure_ascii=False) + "\n")
                fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": f"Final conclusion #{k}"}]}}, ensure_ascii=False) + "\n")

        slice_resps = run_rpc(
            codex_home,
            db_path,
            syn_file,
            [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read_codex_session", "arguments": {"last_turns": 2}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read_codex_session", "arguments": {"turn_start": 3, "turn_end": 4}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read_codex_session", "arguments": {"max_chars": 2200}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_in_session", "arguments": {"query": "Final conclusion #5"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_facets", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "search_codex_sessions", "arguments": {"query": "kv", "repo_filter": "demo-repo", "host_filter": "devbox-01"}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "save_session_digest", "arguments": {"summary": "Refactored cache_pool and verified unit tests", "pitfalls": "pytest exit 1 fixed"}}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "get_session_digests", "arguments": {"repo_filter": "demo-repo"}}},
            ],
        )
        assert '<turn n="7">' in slice_resps[0]["result"]["content"][0]["text"] and '<turn n="1">' not in slice_resps[0]["result"]["content"][0]["text"]
        assert '<turn n="3">' in slice_resps[1]["result"]["content"][0]["text"] and '<turn n="5">' not in slice_resps[1]["result"]["content"][0]["text"]
        compacted = slice_resps[2]["result"]["content"][0]["text"]
        assert len(compacted) <= 2200 and '<turn n="1">' in compacted and "Final conclusion #8" in compacted
        assert "5,final," in slice_resps[3]["result"]["content"][0]["text"]
        facets_text = slice_resps[4]["result"]["content"][0]["text"]
        assert "demo-repo: 1" in facets_text and "devbox-01: 1" in facets_text and "feat/cache-pool: 1" in facets_text
        assert "syn," in slice_resps[5]["result"]["content"][0]["text"]
        assert "Saved digest for session" in slice_resps[6]["result"]["content"][0]["text"]
        assert 'stale="false"' in slice_resps[7]["result"]["content"][0]["text"]

        # In-process tests: handoff_to_codex, only_new watermarks, get_session_status, remote git extraction
        settings = Settings(codex_home=codex_home, db_path=db_path, synonyms_file=syn_file)
        srv = CodexMcpServer(settings)

        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Turn 9 incremental test"}]}}, ensure_ascii=False) + "\n")

        import codex_mcp.server as srv_mod
        calls = []
        clip_calls = []
        orig_run = srv_mod.subprocess.run
        orig_find = CodexMcpServer.find_codex_bin
        orig_clip = CodexMcpServer._copy_to_clipboard
        CodexMcpServer.find_codex_bin = staticmethod(lambda: "/usr/local/bin/codex")
        CodexMcpServer._copy_to_clipboard = staticmethod(lambda msg: (clip_calls.append(msg), "pbcopy")[1])
        srv_mod.subprocess.run = lambda cmd, **kw: (calls.append((cmd, kw.get("input"))), subprocess.CompletedProcess(cmd, 0, stdout="Queued ok", stderr=""))[1]
        try:
            ho = srv.handoff_to_codex({"message": "Continue cache_pool.py", "mode": "both"})
            assert "Queued ok" in ho and "copied to clipboard" in ho and clip_calls == ["Continue cache_pool.py"]
            calls.clear()
            srv.handoff_to_codex({"message": "Run now", "mode": "queue", "auto_resume": True})
            assert "--resume" in calls[0][0]
        finally:
            srv_mod.subprocess.run = orig_run
            CodexMcpServer.find_codex_bin = orig_find
            CodexMcpServer._copy_to_clipboard = orig_clip

        srv.read_watermarks.clear()
        assert '<turn n="9">' in srv.read_codex_session({"session_id": sid})
        assert len(srv._rollout_cache) == 1
        cached_obj = next(iter(srv._rollout_cache.values()))
        assert "No new turns or replies since turn 9" in srv.read_codex_session({"session_id": sid, "only_new": True})
        assert next(iter(srv._rollout_cache.values())) is cached_obj

        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "Turn 9 completed final answer"}]}}, ensure_ascii=False) + "\n")
        mid_new = srv.read_codex_session({"session_id": sid, "only_new": True})
        assert '<turn n="9">' in mid_new and "Turn 9 completed final answer" in mid_new and '<turn n="1">' not in mid_new
        assert len(srv._rollout_cache) == 1 and next(iter(srv._rollout_cache.values())) is not cached_obj
        assert srv.store._index_cache is not None

        srv.save_session_digest({"session_id": sid, "summary": "Summary of turns 1..9"})
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Turn 10 follow-up"}]}}, ensure_ascii=False) + "\n")
        fresh_srv = CodexMcpServer(settings)
        digest_inc = fresh_srv.read_codex_session({"session_id": sid, "only_new": True})
        assert '<prior_digest covered_turns="1..9">' in digest_inc and "Summary of turns 1..9" in digest_inc
        assert '<turn n="10">' in digest_inc and '<turn n="9">' not in digest_inc
        since8 = fresh_srv.read_codex_session({"session_id": sid, "since_turn": 8})
        assert '<turn n="8">' in since8 and '<turn n="10">' in since8 and '<turn n="7">' not in since8

        # Test updated_at refresh, incremental meta scoping, get_session_status + wait_seconds, remote git commits/files
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"timestamp": "2026-12-05T07:40:00Z", "type": "event_msg", "payload": {"type": "task_started"}}, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"timestamp": "2026-12-05T07:40:01Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Turn 11 remote SSH commit"}]}}, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"timestamp": "2026-12-05T07:40:02Z", "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "ssh_git_1", "name": "exec_command", "arguments": {"cmd": "ssh devbox-01 'git commit -am perf'"}}}, ensure_ascii=False) + "\n")
        running_st = fresh_srv.get_session_status({"session_id": sid, "wait_seconds": 1})
        assert "state: running" in running_st and "last_event: task_started" in running_st
        assert "ssh devbox-01" in running_st and "2026-12-05" in running_st and "waited_seconds:" in running_st

        git_out = (
            "[exp/cache-opt 0b13c03c] perf(cache): fuse shard routing\n"
            " src/cache_router.py | 42 ++++++----\n"
            " 1 file changed, 30 insertions(+), 12 deletions(-)\n"
            "See [demo-repo 2266c9d5](https://example.com/commit/2266c9d5)\n"
        )
        wrapped_out = json.dumps({"exit_code": 0, "output": git_out})
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"timestamp": "2026-12-05T07:43:10Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "ssh_git_1", "output": [{"type": "input_text", "text": wrapped_out}]}}, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"timestamp": "2026-12-05T07:43:17Z", "type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "Committed 0b13c03c on exp/cache-opt"}}, ensure_ascii=False) + "\n")

        idle_st = fresh_srv.get_session_status({"session_id": sid})
        assert "state: idle" in idle_st and "last_event: task_complete" in idle_st
        assert "latest_commit:" in idle_st and "0b13c03c" in idle_st
        assert "last_final_preview:" in idle_st and "0b13c03c" in idle_st

        turn11_only = fresh_srv.read_codex_session({"session_id": sid, "since_turn": 11})
        assert "2026-12-05" in turn11_only
        assert 'meta_scope: "turn 11"' in turn11_only or "meta_scope: turn 11" in turn11_only
        assert "exp/cache-opt 0b13c03c: perf(cache): fuse shard routing" in turn11_only
        assert "2266c9d5" not in turn11_only
        assert "src/cache_router.py" in turn11_only
        assert "failed_tools: []" in turn11_only
        assert "total_failed_tools_all_turns:" in turn11_only
        assert "pytest tests/" not in turn11_only.split("<turns>")[0]

        # Deletion cleanup
        rollout.unlink()
        del_resps = run_rpc(codex_home, db_path, syn_file, [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_codex_sessions", "arguments": {}}}])
        assert "No Codex sessions found" in del_resps[0]["result"]["content"][0]["text"]
        conn = sqlite3.connect(str(db_path))
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions_fts").fetchone()[0] == 0
        conn.close()
        print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()

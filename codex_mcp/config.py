"""Configuration, constants, regex patterns, and synonym loading for codex_mcp."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Dict, List

SCHEMA_VERSION = "6"

DEFAULT_SYNONYM_GROUPS: List[List[str]] = []

BOILERPLATE_TAG_RE = re.compile(
    r"<(?:environment_context|permissions instructions|skills_instructions|app-context|"
    r"user_instructions|collaboration_mode|recommended_plugins|codex_internal_context[^>]*)>"
    r".*?"
    r"</(?:environment_context|permissions instructions|skills_instructions|app-context|"
    r"user_instructions|collaboration_mode|recommended_plugins|codex_internal_context)>",
    re.DOTALL | re.IGNORECASE,
)
AGENTS_MD_RE = re.compile(r"#\s*AGENTS\.md instructions[\s\S]*?</INSTRUCTIONS>", re.IGNORECASE)
PASTED_FILE_RE = re.compile(
    r"(?:^|\n)\s*(?:-\s*)?pasted text file:\s*([^\r\n]+?)(?:\.\s*Read this file before continuing|\.\s*$|\s*$)",
    re.IGNORECASE,
)
UUID_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
PATCH_FILE_RE = re.compile(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s+(.+?)\s*$", re.MULTILINE)
TOOL_ERROR_RE = re.compile(r"(?:exit code|exited with code|\"exit_code\")\s*[:=]?\s*([1-9]\d*)", re.IGNORECASE)
EXEC_CMD_EXTRACT_RE = re.compile(r"exec_command\(\s*\{\s*cmd\s*:\s*([`\"'])(.*?)\1", re.DOTALL)
BOUNDARY_CLOSE_RE = re.compile(
    r"</(codex_session|meta|prior_digest|turns|turn|user|work|tools|final|note)>",
    re.IGNORECASE,
)

SSH_HOST_RE = re.compile(
    r"\bssh\b(?:\s+-[A-Za-z]\s+[^\s`\"']+|\s+-[A-Za-z]+)*\s+(?:[A-Za-z0-9_.-]+@)?([A-Za-z0-9_.-]+)"
)
BRANCH_RE = re.compile(
    r"\b((?:feat|fix|bugfix|hotfix|release|codex|exp|perf|refactor|chore|test)/[A-Za-z0-9_.-]+)\b"
)
GIT_COMMIT_OUT_RE = re.compile(r"^\[([A-Za-z0-9_./-]+)\s+([0-9a-f]{7,12})\]\s+(.+)$", re.MULTILINE)
GIT_DIFF_STAT_FILE_RE = re.compile(r"^\s*([A-Za-z0-9_./-]+\.[A-Za-z0-9_+-]+)\s*\|\s*\d+\s+[+-]+", re.MULTILINE)
GIT_MODE_FILE_RE = re.compile(r"^\s*(?:create|delete)\s+mode\s+\d+\s+(.+?)\s*$", re.MULTILINE)
GIT_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)\s*$", re.MULTILINE)
FINAL_COMMIT_RE = re.compile(r"\bcommit\s+`?([0-9a-f]{7,12})`?", re.IGNORECASE)
GIT_URL_REPO_RE = re.compile(
    r"(?:github\.com|gitea[^/]*)/[A-Za-z0-9_.-]+/([A-Za-z0-9_.-]+?)(?:\.git)?(?:\s|$|/)"
)
TILDE_REPO_RE = re.compile(r"~/([A-Za-z0-9][A-Za-z0-9_.-]{1,48})(?=/|\s|`|$)")

IGNORED_REPO_NAMES = {
    "downloads", "desktop", "documents", "tmp", "users", "dev", "models", "case", "src",
    "commit", "tree", "blob", "issues", "pull", "node_modules", "github.com", "test_runs",
    "agents.md", "code", ".git", ".codex", ".gemini", ".ssh", ".cache", ".local", ".venv",
}
IGNORED_HOST_TOKENS = {
    "bash", "sh", "zsh", "python3", "const", "echo", "cat", "ls", "awk", "curl",
    "batchmode", "connecttimeout", "stricthostkeychecking",
}
IGNORED_BRANCHES = {
    "codex/skills", "codex/attachments", "codex/plugins", "codex/config.toml", "codex/config-reference",
    "codex/agents.md", "codex/sessions",
}


@dataclass
class Settings:
    """Runtime settings for Codex session indexing and MCP serving."""

    codex_home: Path
    db_path: Path
    synonyms_file: Path = Path("synonyms.json")

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "Settings":
        """Build settings from environment variables with sensible local defaults."""
        codex_home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
        cache_dir = Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser() / "codex-bridge"
        default_db = cache_dir / "codex_sessions_index.sqlite"
        db_path = Path(os.environ.get("CODEX_SESSIONS_DB", str(default_db))).expanduser()
        default_syn = (base_dir / "synonyms.json") if base_dir else (cache_dir / "synonyms.json")
        syn_file = Path(os.environ.get("CODEX_SYNONYMS_FILE", str(default_syn))).expanduser()
        return cls(
            codex_home=codex_home,
            db_path=db_path,
            synonyms_file=syn_file,
        )


def build_synonyms(synonyms_file: Path) -> Dict[str, List[str]]:
    """Build symmetric domain synonym map merged with optional user JSON overrides."""
    mapping: Dict[str, List[str]] = {}
    for group in DEFAULT_SYNONYM_GROUPS:
        for term in group:
            t = term.lower()
            alts = mapping.setdefault(t, [])
            for peer in group:
                p = peer.lower()
                if p != t and p not in alts:
                    alts.append(p)

    if synonyms_file.is_file():
        try:
            raw = json.loads(synonyms_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, vals in raw.items():
                    if isinstance(vals, list):
                        mapping[str(k).lower()] = [str(x).lower() for x in vals if str(x).strip()]
        except (OSError, json.JSONDecodeError):
            pass
    return mapping

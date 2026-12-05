"""Formatting and path-safety helpers for TOON, YAML, XML boundary tags, and timestamps."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, List

from .config import BOUNDARY_CLOSE_RE


def parse_iso_ts(ts: str) -> float | None:
    """Parse an ISO-8601 timestamp string into a UTC epoch float, or None if invalid."""
    if not ts:
        return None
    try:
        norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def latest_iso_ts(*candidates: str) -> str:
    """Return the newest valid ISO-8601 timestamp among candidates, falling back to first non-empty."""
    best_ts = ""
    best_epoch: float | None = None
    fallback = ""
    for cand in candidates:
        if not cand:
            continue
        if not fallback:
            fallback = cand
        epoch = parse_iso_ts(cand)
        if epoch is not None and (best_epoch is None or epoch > best_epoch):
            best_epoch = epoch
            best_ts = cand
    return best_ts or fallback


def format_local_ts(ts: str) -> str:
    """Format an ISO-8601 timestamp into local timezone display."""
    if not ts:
        return ""
    try:
        norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except ValueError:
        return ts


def is_under_root(path: Path, root: Path) -> bool:
    """Return True if resolved path stays inside resolved root directory."""
    try:
        resolved = path.resolve()
        resolved_root = root.resolve()
        return resolved == resolved_root or resolved_root in resolved.parents
    except OSError:
        return False


def safe_xml_body(text: str) -> str:
    """Escape only exact wrapper closing tags so code blocks stay readable."""
    return BOUNDARY_CLOSE_RE.sub(r"<\/\1>", text)


def toon_cell(val: Any) -> str:
    """Encode a single cell for a compact TOON tabular row."""
    s = " ".join(str(val if val is not None else "").split())
    if not s:
        return '""'
    if any(ch in s for ch in (",", '"', ":", "{", "}", "[", "]")):
        return '"' + s.replace('"', '\\"') + '"'
    return s


def format_toon_table(name: str, columns: List[str], rows: List[List[Any]]) -> str:
    """Format uniform tabular records in Token-Oriented Object Notation (TOON)."""
    header = f"{name}[{len(rows)}]{{{','.join(columns)}}}:"
    return "\n".join([header, *("  " + ",".join(toon_cell(v) for v in row) for row in rows)])


def yaml_scalar(val: Any) -> str:
    """Format a scalar cleanly for YAML metadata."""
    s = str(val if val is not None else "")
    if not s:
        return '""'
    if any(ch in s for ch in (":", "#", "\n", '"', "'")) or s.startswith(("-", "[", "{", " ")):
        return json.dumps(s, ensure_ascii=False)
    return s

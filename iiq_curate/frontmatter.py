"""YAML frontmatter parse and write utilities.

The vault's .md files do NOT currently have frontmatter. This module lets us
read whatever is there (gracefully: returns `{}` for files without) and write
new frontmatter in an idempotent way (only the keys we own are touched; the
body is preserved exactly).

Schema:
  type:             api | blueprint | javadoc | pattern | gotcha | snippet | example
  tags:             [string, ...]
  source:           relative/path/from/vault
  size_lines:       int
  size_chars:       int
  last_indexed:     ISO 8601 timestamp
  indexed_hash:     str  (5-char content hash)
  used_in_count:    int  (only meaningful for snippets)
  graduation_status: draft | promoted | graduated
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from iiq_curate import config

# Keys this module owns. Anything else in the frontmatter is preserved verbatim.
OWNED_KEYS: frozenset[str] = frozenset(
    {
        "type",
        "tags",
        "source",
        "size_lines",
        "size_chars",
        "last_indexed",
        "indexed_hash",
        "used_in_count",
        "graduation_status",
    }
)

VALID_TYPES: frozenset[str] = frozenset(
    {"api", "blueprint", "javadoc", "pattern", "gotcha", "snippet", "example", "unknown"}
)

VALID_GRADUATION: frozenset[str] = frozenset({"draft", "promoted", "graduated"})


# --- Detection ----------------------------------------------------------------


_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\n(.*?)\n---[ \t]*\n",
    re.DOTALL,
)


def has_frontmatter(text: str) -> bool:
    return bool(_FRONTMATTER_RE.match(text))


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split text into (frontmatter_dict, body). Returns ({}, text) if absent."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1)) or {}
        if not isinstance(data, dict):
            data = {}
    except yaml.YAMLError:
        data = {}
    body = text[m.end():]
    return data, body


# --- Type inference -----------------------------------------------------------


def infer_type(rel_path: str) -> str:
    """Infer the `type` field from a vault-relative path."""
    parts = rel_path.split("/")
    if not parts:
        return "unknown"
    folder = parts[0]
    if folder == "blueprints":
        return "blueprint"
    if folder == "javadocs":
        return "javadoc"
    if folder == "learned-patterns":
        # The two files are rule-patterns.md and gotchas.md
        if "gotcha" in rel_path.lower():
            return "gotcha"
        return "pattern"
    if folder == "snippets":
        return "snippet"
    if folder == "examples":
        return "example"
    if folder == "api":
        return "api"
    return "unknown"


def infer_tags(rel_path: str, title: str) -> list[str]:
    """Generate a small tag list from path + title (best-effort)."""
    tags: list[str] = []
    parts = rel_path.split("/")
    if len(parts) > 1:
        tags.append(parts[0])
    # Use the filename stem as a tag if it has a recognised name
    stem = parts[-1].rsplit(".", 1)[0] if parts else ""
    if stem.startswith("XML_"):
        tags.append(stem[4:].lower())
    elif stem and stem != "snippets" and stem != "rule-patterns" and stem != "gotchas":
        tags.append(stem.lower())
    # Title keywords
    for kw in ("Rule", "Workflow", "Application", "Identity", "Bundle"):
        if kw.lower() in title.lower() and kw.lower() not in tags:
            tags.append(kw.lower())
    return sorted(set(tags))[:8]


# --- Writing ------------------------------------------------------------------


def build_frontmatter(
    rel_path: str,
    *,
    size_lines: int,
    size_chars: int,
    indexed_hash: str,
    type_override: str | None = None,
    tags_override: list[str] | None = None,
    used_in_count: int | None = None,
    graduation_status: str = "draft",
) -> dict[str, Any]:
    """Build the canonical frontmatter dict for a file."""
    fm_type = type_override or infer_type(rel_path)
    if fm_type not in VALID_TYPES:
        fm_type = "unknown"
    grad = graduation_status if graduation_status in VALID_GRADUATION else "draft"
    tags = tags_override if tags_override is not None else infer_tags(rel_path, rel_path.rsplit("/", 1)[-1])
    fm: dict[str, Any] = {
        "type": fm_type,
        "tags": tags,
        "source": rel_path,
        "size_lines": size_lines,
        "size_chars": size_chars,
        "last_indexed": datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "indexed_hash": indexed_hash,
        "graduation_status": grad,
    }
    if used_in_count is not None:
        fm["used_in_count"] = int(used_in_count)
    return fm


def _yaml_dump(data: dict) -> str:
    """Stable YAML dump for frontmatter (block style, sorted keys)."""
    return yaml.safe_dump(
        data,
        default_flow_style=False,
        sort_keys=True,
        allow_unicode=True,
        width=4096,
    ).strip()


def render_frontmatter(fm: dict) -> str:
    """Render a frontmatter dict into `---\n...\n---\n` text."""
    return f"---\n{_yaml_dump(fm)}\n---\n"


def apply_frontmatter(text: str, fm: dict, *, merge: bool = True) -> str:
    """Insert or replace frontmatter. If `merge`, only the keys we own are
    overwritten; foreign keys are preserved."""
    existing, body = parse_frontmatter(text)
    if merge:
        merged = {k: v for k, v in existing.items() if k not in OWNED_KEYS}
        merged.update(fm)
    else:
        merged = dict(fm)
    return render_frontmatter(merged) + body


def write_frontmatter_file(path: Path, fm: dict, *, merge: bool = True) -> bool:
    """Write frontmatter to `path`. Returns True if the file was actually
    changed. Idempotent: re-running with the same fm produces no diff."""
    current = path.read_text(encoding="utf-8")
    new = apply_frontmatter(current, fm, merge=merge)
    if new == current:
        return False
    path.write_text(new, encoding="utf-8")
    return True

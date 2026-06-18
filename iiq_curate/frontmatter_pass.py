"""Idempotent frontmatter pass.

Walks all .md files in the vault and ensures each has a YAML frontmatter block
with the canonical schema. By default runs in **preview** mode (prints a diff
plan, writes nothing). Pass `--apply` to actually write.

Idempotency rules:
  * If a file already has frontmatter, we only touch our owned keys. Foreign
    keys (anything outside `OWNED_KEYS` in `frontmatter.py`) are preserved.
  * If our owned values match the existing values, the file is left alone.
  * `last_indexed` is always refreshed when the file's content hash differs
    from the recorded `indexed_hash`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from iiq_curate import config, frontmatter, index


@dataclass
class FrontmatterPlan:
    """One file's planned change."""
    rel_path: str
    status: str  # "create" | "update" | "noop"
    current: dict
    proposed: dict

    def to_dict(self) -> dict:
        return {
            "file": self.rel_path,
            "status": self.status,
            "current": self.current,
            "proposed": self.proposed,
        }


def _build_proposed_fm(entry: index.IndexedFile) -> dict:
    """Build the canonical frontmatter for a file using its IndexedFile metadata."""
    doc = entry.doc
    cur_hash = index.content_hash(doc.text)
    cur_fm = doc.frontmatter
    # Pull forward any existing custom values
    used_in_count = cur_fm.get("used_in_count")
    grad = cur_fm.get("graduation_status", "draft")
    tags = cur_fm.get("tags")  # type: ignore[arg-type]
    fm_type = cur_fm.get("type") or frontmatter.infer_type(doc.rel_path)
    return frontmatter.build_frontmatter(
        doc.rel_path,
        size_lines=len(doc.lines),
        size_chars=len(doc.text),
        indexed_hash=cur_hash,
        type_override=fm_type,
        tags_override=tags if isinstance(tags, list) else None,
        used_in_count=used_in_count if isinstance(used_in_count, int) else None,
        graduation_status=grad if isinstance(grad, str) else "draft",
    )


def _classify(entry: index.IndexedFile, proposed: dict) -> str:
    cur = entry.doc.frontmatter
    if not cur:
        return "create"
    # We treat it as an update only if any of our owned keys differ
    for key, new_val in proposed.items():
        if cur.get(key) != new_val:
            return "update"
    return "noop"


def plan(vault_index: index.VaultIndex | None = None) -> list[FrontmatterPlan]:
    """Return a list of FrontmatterPlan records, one per .md file."""
    if vault_index is None:
        vault_index = index.VaultIndex()
    plans: list[FrontmatterPlan] = []
    for entry in vault_index:
        proposed = _build_proposed_fm(entry)
        status = _classify(entry, proposed)
        plans.append(
            FrontmatterPlan(
                rel_path=entry.doc.rel_path,
                status=status,
                current=entry.doc.frontmatter,
                proposed=proposed,
            )
        )
    return plans


def apply(plans: list[FrontmatterPlan], *, only: tuple[str, ...] = ()) -> int:
    """Apply a list of plans. Returns number of files actually changed.

    `only` filters by status; default is ("create", "update").
    """
    allowed = set(only) or {"create", "update"}
    changed = 0
    for p in plans:
        if p.status not in allowed:
            continue
        path = config.VAULT_ROOT / p.rel_path
        if frontmatter.write_frontmatter_file(path, p.proposed, merge=True):
            changed += 1
    return changed


def render_text(plans: list[FrontmatterPlan], *, limit: int = 10) -> str:
    """Render a compact preview of planned changes."""
    creates = [p for p in plans if p.status == "create"]
    updates = [p for p in plans if p.status == "update"]
    noops = [p for p in plans if p.status == "noop"]
    lines: list[str] = []
    lines.append(f"Frontmatter pass: {len(creates)} create, {len(updates)} update, {len(noops)} noop")
    lines.append("")
    if creates:
        lines.append(f"--- Will create ({len(creates)}) ---")
        for p in creates[:limit]:
            lines.append(f"  + {p.rel_path}")
            lines.append(f"      type: {p.proposed.get('type')}, tags: {p.proposed.get('tags')}")
        if len(creates) > limit:
            lines.append(f"  ... {len(creates) - limit} more")
        lines.append("")
    if updates:
        lines.append(f"--- Will update ({len(updates)}) ---")
        for p in updates[:limit]:
            lines.append(f"  ~ {p.rel_path}")
            # Show diff
            for key in sorted(p.proposed):
                old = p.current.get(key)
                new = p.proposed[key]
                if old != new:
                    lines.append(f"      {key}: {old!r} → {new!r}")
        if len(updates) > limit:
            lines.append(f"  ... {len(updates) - limit} more")
        lines.append("")
    if noops:
        lines.append(f"--- Already correct ({len(noops)}) ---")
        for p in noops[:limit]:
            lines.append(f"  = {p.rel_path}")
        if len(noops) > limit:
            lines.append(f"  ... {len(noops) - limit} more")
    return "\n".join(lines).rstrip()

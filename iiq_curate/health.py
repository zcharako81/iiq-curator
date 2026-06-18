"""Vault health report.

`health(vault_index)` returns a `HealthReport` with:
  - vault counts (md, xml, ajson, with/without frontmatter)
  - cache freshness (how many files need re-index)
  - lint surface (counts by severity + top rules)
  - orphan detection (e.g. blueprint referenced in javadoc but not present)
  - embedding coverage (% of files with vectors)

Render as text or JSON.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iiq_curate import config, frontmatter, index, lint


@dataclass
class HealthReport:
    vault_path: str
    file_counts: dict[str, int] = field(default_factory=dict)
    frontmatter_coverage: dict[str, int] = field(default_factory=dict)
    cache_freshness: dict[str, int] = field(default_factory=dict)
    embedding_coverage: dict[str, Any] = field(default_factory=dict)
    lint_summary: dict[str, Any] = field(default_factory=dict)
    orphans: list[str] = field(default_factory=list)
    settings_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "vault_path": self.vault_path,
            "file_counts": self.file_counts,
            "frontmatter_coverage": self.frontmatter_coverage,
            "cache_freshness": self.cache_freshness,
            "embedding_coverage": self.embedding_coverage,
            "lint_summary": self.lint_summary,
            "orphans": self.orphans,
            "settings": self.settings_summary,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)


def _build_file_counts(vault_index: index.VaultIndex) -> dict[str, int]:
    counts: dict[str, int] = {"md_total": 0, "ajson_total": 0, "xml_total": 0}
    for entry in vault_index:
        counts["md_total"] += 1
        if entry.ajson_path.exists():
            counts["ajson_total"] += 1
    for _xml in index.iter_xml():
        counts["xml_total"] += 1
    return counts


def _build_frontmatter_coverage(vault_index: index.VaultIndex) -> dict[str, int]:
    has = 0
    missing = 0
    incomplete = 0
    for entry in vault_index:
        fm = entry.doc.frontmatter
        if not fm:
            missing += 1
        elif {"type", "last_indexed"} - set(fm.keys()):
            incomplete += 1
        else:
            has += 1
    return {"with": has, "incomplete": incomplete, "missing": missing}


def _build_cache_freshness(vault_index: index.VaultIndex) -> dict[str, int]:
    fresh = stale = orphan_cache = 0
    for entry in vault_index:
        if not entry.ajson_path.exists():
            orphan_cache += 1
        elif entry.needs_reindex:
            stale += 1
        else:
            fresh += 1
    return {"fresh": fresh, "stale": stale, "no_cache": orphan_cache}


def _build_embedding_coverage(vault_index: index.VaultIndex) -> dict[str, Any]:
    with_vec = 0
    without_vec = 0
    total_blocks = 0
    embedded_blocks = 0
    for entry in vault_index:
        if entry.source_embed and (entry.source_embed.get("embeddings") or {}):
            with_vec += 1
        else:
            without_vec += 1
        for block in entry.block_embeds:
            total_blocks += 1
            embs = block.get("embeddings") or {}
            if embs:
                embedded_blocks += 1
    return {
        "files_with_vector": with_vec,
        "files_without_vector": without_vec,
        "blocks_total": total_blocks,
        "blocks_embedded": embedded_blocks,
        "block_embed_pct": round(100 * embedded_blocks / total_blocks, 1) if total_blocks else 0.0,
    }


def _find_orphans(vault_index: index.VaultIndex) -> list[str]:
    """Detect .ajson files with no corresponding .md in the vault.

    The .ajson filename transform is `/` → `_` and `.` → `_`. For example
    `blueprints/XML_Rule.md` becomes `blueprints_XML_Rule_md.ajson`. The
    `.md` extension becomes the suffix `_md`, and any underscores in the
    original filename are preserved. To reverse, we use the inverse of
    `index.ajson_filename_for` and check whether the reconstructed path
    exists in `vault_index.files`.
    """
    orphans: list[str] = []
    known_paths = set(vault_index.files.keys())
    for ajson in sorted(config.EMBEDDING_CACHE_DIR.glob("*.ajson")):
        # Reverse: replace "_" between folders with "/", then "_md" with ".md"
        # We know the canonical transform: rel_path.replace("/", "_").replace(".", "_")
        # To invert: find all valid rel_paths and check.
        # Simpler approach: build the expected ajson filename for each known
        # path and see if this one is in that set.
        found = False
        for rel in known_paths:
            if index.ajson_filename_for(rel) == ajson.name:
                found = True
                break
        if not found:
            orphans.append(f"orphan_ajson: {ajson.name}")
    # Detect .md files with no .ajson counterpart
    for rel, entry in vault_index.files.items():
        if not entry.ajson_path.exists():
            orphans.append(f"missing_cache: {rel}")
    return orphans


def build(vault_index: index.VaultIndex | None = None) -> HealthReport:
    """Build a fresh HealthReport. If `vault_index` is None, builds one."""
    if vault_index is None:
        vault_index = index.VaultIndex()
    findings = lint.lint_vault(vault_index, rules=("frontmatter", "logger", "naming", "log-prefix", "java8"))
    return HealthReport(
        vault_path=str(config.VAULT_ROOT),
        file_counts=_build_file_counts(vault_index),
        frontmatter_coverage=_build_frontmatter_coverage(vault_index),
        cache_freshness=_build_cache_freshness(vault_index),
        embedding_coverage=_build_embedding_coverage(vault_index),
        lint_summary=lint.render_summary(findings),
        orphans=_find_orphans(vault_index),
        settings_summary={
            "min_chars": vault_index.settings.min_chars,
            "embed_blocks": vault_index.settings.embed_blocks,
            "embedding_model": vault_index.model.model_key,
            "embedding_dims": vault_index.model.dims,
        },
    )


def render_text(report: HealthReport) -> str:
    lines: list[str] = []
    lines.append(f"Vault: {report.vault_path}")
    lines.append("")
    lines.append("== Files ==")
    for k, v in sorted(report.file_counts.items()):
        lines.append(f"  {k:18s} {v}")
    lines.append("")
    lines.append("== Frontmatter coverage ==")
    fc = report.frontmatter_coverage
    total = sum(fc.values()) or 1
    for k, v in sorted(fc.items()):
        pct = 100 * v / total
        lines.append(f"  {k:18s} {v:4d}  ({pct:5.1f}%)")
    lines.append("")
    lines.append("== Cache freshness ==")
    cf = report.cache_freshness
    for k, v in sorted(cf.items()):
        lines.append(f"  {k:18s} {v:4d}")
    lines.append("")
    lines.append("== Embedding coverage ==")
    ec = report.embedding_coverage
    for k, v in sorted(ec.items()):
        lines.append(f"  {k:18s} {v}")
    lines.append("")
    lines.append("== Lint summary ==")
    ls = report.lint_summary
    lines.append(f"  total: {ls.get('total', 0)}")
    for sev, n in sorted((ls.get("by_severity") or {}).items()):
        lines.append(f"  {sev:8s} {n}")
    top_rules = list((ls.get("by_rule") or {}).items())[:5]
    if top_rules:
        lines.append("  top rules:")
        for rule, n in top_rules:
            lines.append(f"    {n:4d}  {rule}")
    lines.append("")
    lines.append("== Orphans ==")
    if report.orphans:
        for o in report.orphans[:10]:
            lines.append(f"  {o}")
        if len(report.orphans) > 10:
            lines.append(f"  ... {len(report.orphans) - 10} more")
    else:
        lines.append("  none")
    lines.append("")
    lines.append("== Smart Connections settings ==")
    for k, v in sorted(report.settings_summary.items()):
        lines.append(f"  {k:18s} {v}")
    return "\n".join(lines)

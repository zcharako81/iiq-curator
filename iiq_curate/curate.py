"""Session-end curation ritual.

When invoked with `iiq-curate curate` (or "wrap up" / "end session" from the
iiq-curator subagent), this:

  1. Re-runs pattern detection against the current state of the vault.
  2. Compares against the last proposal (if any) to show what changed.
  3. Writes a new `learned-patterns/_proposals/session-<ts>.md` summarising:
       - new artifacts since the last proposal
       - newly detected candidates
       - deltas in candidate counts
  4. Reports graduation candidates (snippets used 3+ times → blueprint, etc.)
  5. NEVER auto-applies anything. The human reviews and promotes manually.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from iiq_curate import config, index, patterns


@dataclass
class SessionSummary:
    timestamp: str
    new_artifacts: list[str] = field(default_factory=list)
    proposal_path: Path | None = None
    proposal_summary: dict = field(default_factory=dict)
    graduation_candidates: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def has_work(self) -> bool:
        return bool(
            self.new_artifacts
            or self.proposal_summary.get("snippets")
            or self.proposal_summary.get("blueprint_gaps")
            or self.proposal_summary.get("gotchas")
            or self.graduation_candidates
        )


def _list_previous_proposals() -> list[Path]:
    if not config.PROPOSALS_DIR.exists():
        return []
    return sorted(config.PROPOSALS_DIR.glob("*.md"))


def _read_proposal_summary(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.search(r"## Summary\s*\n(.*?)(?:\n##|\Z)", text, re.DOTALL)
    if not m:
        return {}
    block = m.group(1)
    out: dict = {}
    for line in block.splitlines():
        m2 = re.search(r"-\s*([\w\s]+):\s*\*\*(\d+)\*\*", line)
        if m2:
            out[m2.group(1).strip().lower().replace(" ", "_")] = int(m2.group(2))
    return out


def _list_artifacts_after(timestamp_iso: str) -> list[str]:
    """List .xml / .md files modified after `timestamp_iso`."""
    if not timestamp_iso:
        return []
    try:
        cutoff = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
    except ValueError:
        return []
    out: list[str] = []
    for path in list(index.iter_xml()) + list(index.iter_markdown()):
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            continue
        if mtime > cutoff:
            out.append(index.relpath(path))
    return sorted(out)


def _find_graduation_candidates(vault_index: index.VaultIndex) -> list[str]:
    """Snippets with used_in_count >= 3 are graduation candidates for blueprint status."""
    candidates: list[str] = []
    snippets_path = config.VAULT_ROOT / "snippets" / "snippets.md"
    if not snippets_path.exists():
        return candidates
    text = snippets_path.read_text(encoding="utf-8")
    # Each snippet heading: "## snippet-name.bsh" followed by "**Used in:** N/..."
    for m in re.finditer(
        r"##\s+(snippet-[\w\-.]+).*?\*\*Used in:\*\*\s*(\d+)/(\d+)",
        text,
        re.DOTALL,
    ):
        name, used, total = m.group(1), int(m.group(2)), int(m.group(3))
        if used >= 3:
            candidates.append(
                f"{name} — used in {used}/{total} artifacts; consider graduating to blueprints/"
            )
    return candidates


def curate(
    vault_index: index.VaultIndex | None = None,
    *,
    write: bool = True,
) -> SessionSummary:
    """Run the session-end ritual. Returns a SessionSummary describing what
    was found and (optionally) writes a proposal file."""
    if vault_index is None:
        vault_index = index.VaultIndex()

    ts = datetime.now(tz=timezone.utc)
    ts_iso = ts.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Build a fresh proposal
    proposal = patterns.build_proposal(vault_index)

    # 2. Compare against the last proposal
    prev = _list_previous_proposals()
    last_path: Path | None = prev[-1] if prev else None
    last_summary: dict = _read_proposal_summary(last_path) if last_path else {}

    # 3. List new artifacts since last proposal
    new_artifacts: list[str] = []
    if last_path:
        new_artifacts = _list_artifacts_after(last_summary.get("timestamp", ts_iso))
    else:
        # First run: list everything
        new_artifacts = [
            index.relpath(p)
            for p in list(index.iter_xml()) + list(index.iter_markdown())
        ]

    # 4. Find graduation candidates
    graduation = _find_graduation_candidates(vault_index)

    # 5. Compute deltas vs last proposal
    notes: list[str] = []
    for key in ("snippets", "blueprint_gaps", "gotchas"):
        new_v = proposal.summary.get(key, 0)
        old_v = last_summary.get(key, 0)
        delta = new_v - old_v
        if delta != 0:
            notes.append(f"{key}: {old_v} → {new_v} ({'+' if delta >= 0 else ''}{delta})")
    if last_path is None:
        notes.append("First curation run; no prior proposal to diff against.")

    # 6. Write the proposal
    proposal_path: Path | None = None
    if write and proposal.has_candidates():
        proposal_path = patterns.write_proposal(proposal)

    return SessionSummary(
        timestamp=ts_iso,
        new_artifacts=new_artifacts,
        proposal_path=proposal_path,
        proposal_summary=proposal.summary,
        graduation_candidates=graduation,
        notes=notes,
    )


def render_text(summary: SessionSummary) -> str:
    lines: list[str] = []
    lines.append(f"Session-end curation — {summary.timestamp}")
    lines.append("")
    if summary.new_artifacts:
        lines.append(f"== New/changed artifacts since last proposal ({len(summary.new_artifacts)}) ==")
        for a in summary.new_artifacts[:15]:
            lines.append(f"  + {a}")
        if len(summary.new_artifacts) > 15:
            lines.append(f"  ... {len(summary.new_artifacts) - 15} more")
        lines.append("")
    lines.append("== Current proposal ==")
    for k, v in sorted(summary.proposal_summary.items()):
        lines.append(f"  {k:18s} {v}")
    if summary.proposal_path:
        lines.append(f"  written: {summary.proposal_path.relative_to(config.VAULT_ROOT)}")
    lines.append("")
    if summary.graduation_candidates:
        lines.append("== Graduation candidates ==")
        for g in summary.graduation_candidates:
            lines.append(f"  ★ {g}")
        lines.append("")
    if summary.notes:
        lines.append("== Notes ==")
        for n in summary.notes:
            lines.append(f"  - {n}")
    if not summary.has_work():
        lines.append("Vault is clean. No new artifacts, no new candidates, no graduations.")
    return "\n".join(lines)

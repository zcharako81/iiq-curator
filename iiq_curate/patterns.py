"""Pattern detection + curation proposal engine.

Scans the vault for signals that a new pattern / snippet / gotcha / blueprint
should be promoted into `learned-patterns/`, `snippets/`, or `blueprints/`.

Detection signals (v1):
  1. **Repeated boilerplate** — code blocks in `examples/*.xml` that appear
     verbatim 2+ times → snippet candidate.
  2. **API sequences missing from blueprints** — for each .md javadoc, if
     a Common Code Pattern uses APIs that don't have a corresponding
     blueprint, surface a blueprint candidate.
  3. **Non-obvious gotcha candidates** — XML in `examples/*.xml` that
     contains `try { ... } catch (Exception e) { myLog.error(...); }` and
     no matching gotcha exists → gotcha candidate.

Writes proposals to `learned-patterns/_proposals/<ts>-<slug>.md`. NEVER
auto-applies. Caller must review and run `iiq-curate promote <file>` to merge
into the canonical location.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from iiq_curate import config, index

# --- Code-block extraction ----------------------------------------------------


_FENCE_RE = re.compile(r"```(\w*)\n(.*?)```", re.DOTALL)
_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)


def _extract_code_blocks(text: str) -> list[tuple[str, str]]:
    """Return list of (lang, body) for every fenced code block."""
    return [(m.group(1) or "", m.group(2)) for m in _FENCE_RE.finditer(text)]


def _extract_cdata(text: str) -> list[str]:
    return [m.group(1) for m in _CDATA_RE.finditer(text)]


def _normalize_code(s: str) -> str:
    """Normalize whitespace for boilerplate fingerprinting."""
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"//[^\n]*", "", s)
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.DOTALL)
    return s


def _fingerprint(s: str, n: int = 12) -> str:
    """Stable short hash for boilerplate detection."""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:n]


# --- Detection data classes ---------------------------------------------------


@dataclass
class SnippetCandidate:
    fingerprint: str
    lang: str
    body: str
    occurrences: list[tuple[str, str]] = field(default_factory=list)  # (file, context_label)
    used_in_count: int = 0


@dataclass
class BlueprintCandidate:
    javadoc_file: str
    api_class: str
    reason: str
    sample_pattern: str = ""


@dataclass
class GotchaCandidate:
    source_file: str
    error_text: str
    context: str = ""


@dataclass
class Proposal:
    timestamp: str
    candidates: list[SnippetCandidate] = field(default_factory=list)
    blueprints: list[BlueprintCandidate] = field(default_factory=list)
    gotchas: list[GotchaCandidate] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def has_candidates(self) -> bool:
        return bool(self.candidates or self.blueprints or self.gotchas)


# --- Detection functions ------------------------------------------------------


def _existing_pattern_signatures() -> set[str]:
    """Fingerprint every existing snippet and learned pattern for dedup."""
    sigs: set[str] = set()
    for folder in ("snippets", "learned-patterns"):
        for path in (config.VAULT_ROOT / folder).rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            for _lang, body in _extract_code_blocks(text):
                sigs.add(_fingerprint(_normalize_code(body)))
    return sigs


def _existing_blueprints() -> set[str]:
    """Names of all existing blueprint classes."""
    names: set[str] = set()
    for path in (config.VAULT_ROOT / "blueprints").glob("XML_*.md"):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"#\s*SailPoint Object:\s*(\w+)", text):
            names.add(m.group(1))
    return names


def detect_snippets(min_occurrences: int = 2) -> list[SnippetCandidate]:
    """Find code blocks in examples/ that appear 2+ times and aren't already a snippet."""
    existing = _existing_pattern_signatures()
    by_fp: dict[str, SnippetCandidate] = {}
    for xml_path in index.iter_xml():
        rel = index.relpath(xml_path)
        text = xml_path.read_text(encoding="utf-8")
        cdata_blocks = _extract_cdata(text)
        for body in cdata_blocks:
            if len(body.strip()) < 30:
                continue
            norm = _normalize_code(body)
            if not norm:
                continue
            fp = _fingerprint(norm)
            if fp in existing:
                continue
            cand = by_fp.get(fp)
            if cand is None:
                cand = SnippetCandidate(fingerprint=fp, lang="java", body=body.strip())
                by_fp[fp] = cand
            cand.occurrences.append((rel, xml_path.stem))
    out = [c for c in by_fp.values() if len(c.occurrences) >= min_occurrences]
    for c in out:
        c.used_in_count = len(c.occurrences)
    return out


def detect_blueprint_gaps(vault_index: index.VaultIndex) -> list[BlueprintCandidate]:
    """For every javadoc whose API class has no blueprint, emit a candidate."""
    existing = _existing_blueprints()
    candidates: list[BlueprintCandidate] = []
    for entry in vault_index:
        rel = entry.doc.rel_path
        if not rel.startswith("javadocs/"):
            continue
        # Extract class name from "sailpoint.object.Foo" first line
        m = re.search(r"sailpoint\.object\.(\w+)", entry.doc.text)
        if not m:
            continue
        cls = m.group(1)
        if cls in existing:
            continue
        # Extract the longest code block as a full sample pattern
        sample_text = ""
        best_body = ""
        for _lang, body in _extract_code_blocks(entry.doc.text):
            if len(body) > len(best_body):
                best_body = body
        if best_body:
            sample_text = best_body.strip()[:1200]
        candidates.append(
            BlueprintCandidate(
                javadoc_file=rel,
                api_class=cls,
                reason=f"No blueprint/XML_{cls}.md exists for {cls}.",
                sample_pattern=sample_text,
            )
        )
    return candidates


def detect_gotchas() -> list[GotchaCandidate]:
    """Find error-string literals in examples/ that don't have a corresponding
    gotcha entry in learned-patterns/gotchas.md."""
    known: set[str] = set()
    gotchas_path = config.VAULT_ROOT / "learned-patterns" / "gotchas.md"
    if gotchas_path.exists():
        text = gotchas_path.read_text(encoding="utf-8")
        for m in re.finditer(r"\*\*(?:Symptom|Error):\*\*\s*[`\"']?([^`\"'\n]+)", text):
            known.add(m.group(1).strip().lower())

    out: list[GotchaCandidate] = []
    for xml_path in index.iter_xml():
        rel = index.relpath(xml_path)
        text = xml_path.read_text(encoding="utf-8")
        cdata = _extract_cdata(text)
        for block in cdata:
            # Find error strings inside log calls or thrown exceptions
            for m in re.finditer(
                r"(?:throw new \w+\([\"']|myLog\.\w+\([\"'])([^\"'\n]{10,100})",
                block,
            ):
                err = m.group(1).strip()
                key = err.lower()
                if any(k in key for k in known):
                    continue
                out.append(GotchaCandidate(source_file=rel, error_text=err, context=block[:200]))
    return out


# --- Top-level orchestrator ----------------------------------------------------


def build_proposal(vault_index: index.VaultIndex | None = None) -> Proposal:
    if vault_index is None:
        vault_index = index.VaultIndex()
    snippets = detect_snippets()
    blueprints = detect_blueprint_gaps(vault_index)
    gotchas = detect_gotchas()
    return Proposal(
        timestamp=datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        candidates=snippets,
        blueprints=blueprints,
        gotchas=gotchas,
        summary={
            "snippets": len(snippets),
            "blueprint_gaps": len(blueprints),
            "gotchas": len(gotchas),
        },
    )


def render_proposal_markdown(proposal: Proposal) -> str:
    """Render the proposal as a human-readable markdown file."""
    lines: list[str] = []
    lines.append(f"# Curation Proposal — {proposal.timestamp}")
    lines.append("")
    lines.append(
        "This file is a **proposal** generated by `iiq-curator patterns`. "
        "It is **never** auto-applied. Review each section and, if accepted, "
        "move its contents to the appropriate canonical location:"
    )
    lines.append("")
    lines.append("- `snippets/snippets.md` — boilerplate shared 2+ times")
    lines.append("- `blueprints/XML_<Class>.md` — object templates")
    lines.append("- `learned-patterns/gotchas.md` — non-obvious fixes")
    lines.append("- `learned-patterns/rule-patterns.md` — recurring rule patterns")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Snippet candidates: **{proposal.summary.get('snippets', 0)}**")
    lines.append(f"- Blueprint gaps: **{proposal.summary.get('blueprint_gaps', 0)}**")
    lines.append(f"- Gotcha candidates: **{proposal.summary.get('gotchas', 0)}**")
    lines.append("")

    if proposal.candidates:
        lines.append("---")
        lines.append("")
        lines.append("## Snippet Candidates")
        lines.append("")
        for c in proposal.candidates:
            lines.append(f"### {c.fingerprint}  (used in {c.used_in_count} files)")
            lines.append("")
            for f, label in c.occurrences:
                lines.append(f"- `{f}` :: {label}")
            lines.append("")
            lines.append("```" + (c.lang or ""))
            lines.append(c.body[:600] + ("..." if len(c.body) > 600 else ""))
            lines.append("```")
            lines.append("")

    if proposal.blueprints:
        lines.append("---")
        lines.append("")
        lines.append("## Blueprint Gaps")
        lines.append("")
        for b in proposal.blueprints:
            lines.append(f"### {b.api_class}  —  source: `{b.javadoc_file}`")
            lines.append("")
            lines.append(b.reason)
            if b.sample_pattern:
                lines.append("")
                lines.append("Sample pattern from javadoc:")
                lines.append("")
                lines.append("```java")
                lines.append(b.sample_pattern)
                lines.append("```")
            lines.append("")

    if proposal.gotchas:
        lines.append("---")
        lines.append("")
        lines.append("## Gotcha Candidates")
        lines.append("")
        for g in proposal.gotchas:
            lines.append(f"### {g.source_file}")
            lines.append("")
            lines.append(f"- Error string: `{g.error_text}`")
            if g.context:
                lines.append(f"- Context: `{g.context[:160].strip()}`")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_proposal(proposal: Proposal) -> Path:
    config.ensure_dirs()
    slug = proposal.timestamp.replace(":", "").replace("-", "").replace("T", "-").replace("Z", "")[:15]
    out = config.PROPOSALS_DIR / f"{slug}-proposal.md"
    out.write_text(render_proposal_markdown(proposal), encoding="utf-8")
    return out


def render_text_summary(proposal: Proposal) -> str:
    lines: list[str] = []
    lines.append(f"Pattern detection — {proposal.timestamp}")
    lines.append("")
    lines.append(f"  Snippet candidates (used 2+ times):  {proposal.summary.get('snippets', 0)}")
    lines.append(f"  Blueprint gaps:                       {proposal.summary.get('blueprint_gaps', 0)}")
    lines.append(f"  Gotcha candidates:                    {proposal.summary.get('gotchas', 0)}")
    lines.append("")
    if proposal.candidates:
        lines.append("Top snippet candidates:")
        for c in proposal.candidates[:5]:
            lines.append(f"  {c.fingerprint}  used in {c.used_in_count} files  (e.g. {c.occurrences[0][0]})")
        if len(proposal.candidates) > 5:
            lines.append(f"  ... {len(proposal.candidates) - 5} more")
    return "\n".join(lines)

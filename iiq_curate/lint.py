"""AGENTS.md conformance linter.

Enforces the standards documented in a project's `AGENTS.md`:

1. Custom logger import: every BeanShell rule must import `Log` + `LogFactory`
   and call `LogFactory.getLog(...)` with one of the allowed loggers
   (configurable via `config.STANDARD_LOGGER` / `config.ALLOWED_LOGGERS`).
2. Log message prefix: every `myLog.<level>(...)` call should start with
   `[CUSTOM LOG]`.
3. Naming convention: created objects are prefixed with the project's
   configured prefix (e.g. `PRJ-<objectType>-<name>`, configurable via
   `config.NAMING_PREFIX`).
4. Java 1.8 source/target: no `var`, `List.of`, `Map.of`, `Set.of`.
5. Frontmatter presence: every .md file should have a YAML frontmatter block
   with at least `type` and `last_indexed` keys.

`lint(path=None)` returns a list of `LintFinding` records. Callers decide how
to render them (text, JSON, exit code).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from iiq_curate import config, frontmatter, index

# --- Imports detection --------------------------------------------------------

_LOG_IMPORT_RE = re.compile(
    r"import\s+org\.apache\.commons\.logging\.(Log|LogFactory)\s*;",
    re.IGNORECASE,
)
_LOG_GETLOG_RE = re.compile(
    r"LogFactory\.getLog\s*\(\s*[\"']([^\"']+)[\"']\s*\)"
)
_LOG_CALL_RE = re.compile(
    r"myLog\s*\.\s*(trace|debug|info|warn|error|fatal)\s*\(\s*[\"']([^\"']*)",
    re.IGNORECASE,
)
_NAMING_RE = re.compile(r"<(Rule|Workflow|TaskDefinition|Application|EmailTemplate|Form|Bundle|Certification|Policy)\s+name=\"([^\"]+)\"")
_XML_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class LintFinding:
    file: str
    line: int | None
    rule: str
    severity: Severity
    message: str
    excerpt: str = ""

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "rule": self.rule,
            "severity": self.severity.value,
            "message": self.message,
            "excerpt": self.excerpt,
        }


# --- Per-file checkers --------------------------------------------------------


def _check_logger(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    findings: list[LintFinding] = []
    cdata_blocks = _XML_CDATA_RE.findall(text)
    if not cdata_blocks:
        # Plain markdown (e.g. javadocs, gotchas) — nothing to lint for loggers
        return findings

    # Only flag missing logger imports if the CDATA actually uses `myLog.*`.
    # Form validation scripts, ProvisioningRule transforms, etc. don't need a
    # logger — they return values. Forcing logger imports in those cases is
    # a false positive.
    uses_mylog = any(re.search(r"\bmyLog\s*\.\s*(trace|debug|info|warn|error|fatal)\b", b) for b in cdata_blocks)
    if not uses_mylog:
        return findings

    has_log_import = any(_LOG_IMPORT_RE.search(b) for b in cdata_blocks)
    has_factory_import = any(re.search(r"import\s+org\.apache\.commons\.logging\.LogFactory\s*;", b) for b in cdata_blocks)

    if not has_log_import:
        findings.append(
            LintFinding(
                file=file.rel_path,
                line=None,
                rule="logger.missing-import",
                severity=Severity.ERROR,
                message="BeanShell code missing `import org.apache.commons.logging.Log` / `LogFactory`.",
                excerpt=_excerpt_from_cdata(cdata_blocks[0]),
            )
        )
    if has_log_import and not has_factory_import:
        findings.append(
            LintFinding(
                file=file.rel_path,
                line=None,
                rule="logger.missing-factory",
                severity=Severity.ERROR,
                message="Missing `import org.apache.commons.logging.LogFactory`.",
            )
        )

    # Check getLog call uses an allowed logger
    for block in cdata_blocks:
        for m in _LOG_GETLOG_RE.finditer(block):
            logger_name = m.group(1)
            if logger_name not in config.ALLOWED_LOGGERS:
                findings.append(
                    LintFinding(
                        file=file.rel_path,
                        line=None,
                        rule="logger.unknown-name",
                        severity=Severity.ERROR,
                        message=(
                            f"Unknown logger name `{logger_name}`. "
                            f"Allowed: {sorted(config.ALLOWED_LOGGERS)}."
                        ),
                        excerpt=m.group(0),
                    )
                )
            elif logger_name == config.LEGACY_LOGGER:
                findings.append(
                    LintFinding(
                        file=file.rel_path,
                        line=None,
                        rule="logger.legacy-name",
                        severity=Severity.WARNING,
                        message=(
                            f"Logger `{logger_name}` is the legacy name. "
                            f"AGENTS.md standard is `{config.STANDARD_LOGGER}`."
                        ),
                        excerpt=m.group(0),
                    )
                )
    return findings


def _check_log_prefix(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    findings: list[LintFinding] = []
    cdata_blocks = _XML_CDATA_RE.findall(text)
    for block in cdata_blocks:
        for m in _LOG_CALL_RE.finditer(block):
            level, msg = m.group(1), m.group(2)
            if not msg.startswith(config.LOG_PREFIX):
                findings.append(
                    LintFinding(
                        file=file.rel_path,
                        line=None,
                        rule="log.missing-prefix",
                        severity=Severity.WARNING,
                        message=(
                            f"Log call `myLog.{level}(...)` message does not start with "
                            f"`{config.LOG_PREFIX}`. Prefix: `{msg[:30]}...`"
                        ),
                        excerpt=m.group(0),
                    )
                )
    return findings


def _check_java8(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    findings: list[LintFinding] = []
    cdata_blocks = _XML_CDATA_RE.findall(text)
    for block in cdata_blocks:
        for pattern, why in config.JAVA_9_FORBIDDEN_PATTERNS:
            for m in re.finditer(pattern, block):
                findings.append(
                    LintFinding(
                        file=file.rel_path,
                        line=None,
                        rule="java9.forbidden",
                        severity=Severity.ERROR,
                        message=why,
                        excerpt=m.group(0),
                    )
                )
    return findings


def _check_naming(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    findings: list[LintFinding] = []
    for m in _NAMING_RE.finditer(text):
        obj_type, name = m.group(1), m.group(2)
        if not name.startswith(config.NAMING_PREFIX):
            findings.append(
                LintFinding(
                    file=file.rel_path,
                    line=None,
                    rule="naming.missing-prefix",
                    severity=Severity.WARNING,
                    message=(
                        f"{obj_type} name `{name}` does not start with `{config.NAMING_PREFIX}`."
                    ),
                    excerpt=m.group(0),
                )
            )
    return findings


def _check_frontmatter(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    # Use the parsed frontmatter from the MarkdownDoc (not the text, which
    # is body-only and has frontmatter stripped by index.read_markdown).
    fm = file.frontmatter
    if not fm:
        return [
            LintFinding(
                file=file.rel_path,
                line=None,
                rule="frontmatter.missing",
                severity=Severity.WARNING,
                message="Missing YAML frontmatter. Run `iiq-curate frontmatter --apply`.",
            )
        ]
    missing = {"type", "last_indexed"} - set(fm.keys())
    if missing:
        return [
            LintFinding(
                file=file.rel_path,
                line=None,
                rule="frontmatter.incomplete",
                severity=Severity.WARNING,
                message=f"Frontmatter missing required keys: {sorted(missing)}.",
            )
        ]
    return []


def _excerpt_from_cdata(text: str, max_chars: int = 80) -> str:
    snippet = text.strip().splitlines()
    first = snippet[0] if snippet else ""
    return first[:max_chars] + ("..." if len(first) > max_chars else "")


# --- Public entry point -------------------------------------------------------


def lint_file(file: index.MarkdownDoc, *, rules: tuple[str, ...] = ()) -> list[LintFinding]:
    """Run all linter checks on a single MarkdownDoc. `rules` filters by rule id (empty = all).

    The `frontmatter` check is skipped for .xml files (they have DOCTYPE, not YAML frontmatter).
    """
    text = file.text
    is_xml = file.path.suffix.lower() == ".xml"
    checkers = (
        ("logger", _check_logger),
        ("log-prefix", _check_log_prefix),
        ("java8", _check_java8),
        ("naming", _check_naming),
        ("frontmatter", _check_frontmatter if not is_xml else _no_op_check),
    )
    findings: list[LintFinding] = []
    for tag, checker in checkers:
        if rules and tag not in rules:
            continue
        findings.extend(checker(file, text))
    return findings


def _no_op_check(file: index.MarkdownDoc, text: str) -> list[LintFinding]:
    """No-op checker used to skip a rule for certain file types."""
    return []


def lint_path(path: Path, *, rules: tuple[str, ...] = ()) -> list[LintFinding]:
    """Lint a single file (md or xml). Returns findings."""
    if not path.exists():
        return [
            LintFinding(
                file=str(path),
                line=None,
                rule="fs.not-found",
                severity=Severity.ERROR,
                message="File does not exist.",
            )
        ]
    if path.suffix == ".md":
        doc = index.read_markdown(path)
        return lint_file(doc, rules=rules)
    if path.suffix == ".xml":
        # Read raw, build a synthetic MarkdownDoc with the XML as text
        text = path.read_text(encoding="utf-8")
        from iiq_curate.index import MarkdownDoc
        doc = MarkdownDoc(
            path=path,
            rel_path=index.relpath(path),
            text=text,
            lines=text.splitlines(),
            title=path.stem,
            sections=[],
            frontmatter={},
        )
        return lint_file(doc, rules=rules)
    return []


def lint_vault(vault_index: index.VaultIndex, *, rules: tuple[str, ...] = ()) -> list[LintFinding]:
    """Lint every .md file in the vault index. Also walks .xml examples."""
    findings: list[LintFinding] = []
    for entry in vault_index:
        findings.extend(lint_file(entry.doc, rules=rules))
    for xml_path in index.iter_xml():
        findings.extend(lint_path(xml_path, rules=rules))
    return findings


# --- Renderers ----------------------------------------------------------------


def render_text(findings: list[LintFinding]) -> str:
    """Group by file, render as human-readable text."""
    if not findings:
        return "No lint findings."
    by_file: dict[str, list[LintFinding]] = {}
    for f in findings:
        by_file.setdefault(f.file, []).append(f)
    lines: list[str] = []
    for fname in sorted(by_file):
        lines.append(f"--- {fname} ---")
        for f in by_file[fname]:
            tag = f"[{f.severity.value.upper()}]"
            line = f"  {tag} {f.rule}: {f.message}"
            if f.excerpt:
                line += f"\n      e.g. {f.excerpt}"
            lines.append(line)
        lines.append("")
    return "\n".join(lines).rstrip()


def render_summary(findings: list[LintFinding]) -> dict:
    """Compact summary for JSON output."""
    by_sev: dict[str, int] = {s.value: 0 for s in Severity}
    by_rule: dict[str, int] = {}
    for f in findings:
        by_sev[f.severity.value] = by_sev.get(f.severity.value, 0) + 1
        by_rule[f.rule] = by_rule.get(f.rule, 0) + 1
    return {
        "total": len(findings),
        "by_severity": by_sev,
        "by_rule": dict(sorted(by_rule.items(), key=lambda kv: -kv[1])),
    }

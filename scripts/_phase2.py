#!/usr/bin/env python3
"""Phase 2: Ingest IIQ 8.5 PDF docs + Javadoc HTML into RAG.

Batch A: Extract all PDFs from web/doc/pdf/ → .md wrappers
Batch B: Convert key Javadoc HTML → .md (classes not already in iiq-reference/javadocs/)

Usage:
  python3 scripts/_phase2.py preview
  python3 scripts/_phase2.py apply
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from iiq_curate import config

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT = SCRIPT_DIR.parent
VAULT = config.VAULT_ROOT
EXAMPLES = VAULT / "examples"
JAVADOCS = VAULT / "javadocs"
PDF_SRC = PROJECT / "web/doc/pdf"
JAVADOC_SRC = PROJECT / "web/doc/javadoc"


def _slug(name: str) -> str:
    """Create a clean filename slug from a PDF title."""
    s = name.replace(" ", "-")
    s = re.sub(r"[^A-Za-z0-9_-]", "", s)
    while "--" in s:
        s = s.replace("--", "-")
    return s.strip("-")


def extract_pdf_text(pdf_path: Path) -> str | None:
    """Extract text from PDF using pdftotext."""
    try:
        result = subprocess.run(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            capture_output=True, text=True, timeout=120
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
        return None
    except Exception:
        return None


def process_pdf(pdf_path: Path, *, force: bool = False) -> tuple[bool, str]:
    """Extract PDF text and create .md wrapper. Returns (changed, reason)."""
    stem = pdf_path.stem  # e.g. "8.5_IdentityIQ_Application_Configuration"
    short_name = stem.replace("8.5_IdentityIQ_", "").replace("8.5_", "")
    md_name = f"IIQ85-{short_name}.md"
    md_path = EXAMPLES / md_name
    
    # Check if already exists and not forced
    if md_path.exists() and not force:
        # Quick content check - skip if same
        if md_path.stat().st_size > 1000:
            return (False, "already exists")
    
    # Extract text
    text = extract_pdf_text(pdf_path)
    if not text or len(text.strip()) < 100:
        return (False, f"extraction yielded {len(text or '')} chars")
    
    # Truncate very long texts (pdftotext might produce huge output)
    max_chars = 80000
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[...truncated at 80K chars...]\n"
    
    # Remove form-feed characters
    text = text.replace('\f', '\n\n')
    
    # Build frontmatter
    h = hashlib.sha256(text.encode()).hexdigest()[:6]
    rel = pdf_path.relative_to(PROJECT)
    
    content = [
        "---",
        f"type: iiq-documentation",
        f"tags: [iiq85, documentation, pdf]",
        f"source: {rel.as_posix()}",
        f"ingested: {datetime.now(tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"content_hash: {h}",
        f"title: \"{stem}\"",
        "---",
        "",
        f"# IdentityIQ 8.5 — {short_name.replace('_', ' ')}",
        "",
        f"**Source:** `{rel.as_posix()}`",
        "",
        "```text",
        text.rstrip(),
        "",
        "```",
        "",
    ]
    
    md_path.parent.mkdir(parents=True, exist_ok=True)
    if md_path.exists() and md_path.read_text() == "\n".join(content):
        return (False, "unchanged")
    
    md_path.write_text("\n".join(content), encoding="utf-8")
    return (True, "created")


# --- Javadoc processing -------------------------------------------------------

# Key IIQ classes to add to javadocs/ that are commonly used in BeanShell rules
KEY_JAVADOC_CLASSES = {
    # sailpoint.object - already have 33, add important missing ones
    "sailpoint/object/ProvisioningTransaction.html": "ProvisioningTransaction.md",
    "sailpoint/object/IdentityRequestItem.html": "IdentityRequestItem.md",
    "sailpoint/object/Link.html": "Link.md",
    "sailpoint/object/PolicyViolation.html": "PolicyViolation.md",
    "sailpoint/object/Certification.html": "Certification.md",
    "sailpoint/object/CertificationItem.html": "CertificationItem.md",
    "sailpoint/object/WorkItem.html": "WorkItem.md",
    "sailpoint/object/ApprovalSet.html": "ApprovalSet.md",
    "sailpoint/object/Workflow.html": "Workflow.md",
    "sailpoint/object/WorkflowCase.html": "WorkflowCase.md",
    "sailpoint/object/TaskResult.html": "TaskResult.md",
    "sailpoint/object/TaskSchedule.html": "TaskSchedule.md",
    "sailpoint/object/Application.html": "Application.md",
    "sailpoint/object/ManagedResource.html": "ManagedResource.md",
    "sailpoint/object/Schema.html": "Schema.md",
    "sailpoint/object/Field.html": "Field.md",
    "sailpoint/object/Form.html": "Form.md",
    "sailpoint/object/FormItem.html": "FormItem.md",
    "sailpoint/object/Configuration.html": "Configuration.md",
    "sailpoint/object/IdentitySelector.html": "IdentitySelector.md",
    # sailpoint.tools - utility classes
    "sailpoint/tools/GeneralException.html": "GeneralException.md",
    "sailpoint/tools/JdbcUtil.html": "JdbcUtil.md",
    "sailpoint/tools/JsonHelper.html": "JsonHelper.md",
    "sailpoint/tools/Message.html": "Message.md",
    "sailpoint/tools/ldap/LDAPUtil.html": "LDAPUtil.md",
    # sailpoint.connector
    "sailpoint/connector/AbstractConnector.html": "AbstractConnector.md",
    # sailpoint.workflow - workflow libraries
    "sailpoint/workflow/ApprovalLibrary.html": "ApprovalLibrary.md",
    "sailpoint/workflow/IdentityLibrary.html": "IdentityLibrary.md",
    "sailpoint/workflow/LCMLibrary.html": "LCMLibrary.md",
    "sailpoint/workflow/RoleLibrary.html": "RoleLibrary.md",
    "sailpoint/workflow/WorkflowContext.html": "WorkflowContext.md",
    "sailpoint/workflow/StandardWorkflowHandler.html": "StandardWorkflowHandler.md",
}


def html_to_md(html_path: Path) -> str:
    """Extract class description + method signatures from javadoc HTML."""
    text = html_path.read_text(encoding="utf-8", errors="replace")
    
    # Extract class name
    title = ""
    m = re.search(r'<title>([^<]+)</title>', text)
    if m:
        title = m.group(1).split(".")[-1].strip()
    
    # Extract class description (first paragraph after header)
    desc = ""
    m = re.search(r'<div class="description">\s*(.*?)\s*</div>', text, re.DOTALL)
    if m:
        desc_html = m.group(1)
        desc = re.sub(r'<[^>]+>', '', desc_html)
        desc = re.sub(r'\s+', ' ', desc).strip()
    
    # Extract method summary table
    methods = []
    method_rows = re.findall(
        r'<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>',
        text, re.DOTALL
    )
    for mod, sig, comment in method_rows[:40]:  # limit to 40 methods
        sig_clean = re.sub(r'<[^>]+>', '', sig).strip()
        comment_clean = re.sub(r'<[^>]+>', '', comment).strip()
        comment_clean = re.sub(r'\s+', ' ', comment_clean)
        if sig_clean and not sig_clean.startswith('Modifier'):
            methods.append(f"- `{sig_clean}` — {comment_clean[:120]}")
    
    # Extract constructor summary
    constructors = []
    con_rows = re.findall(
        r'<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>',
        text, re.DOTALL
    )
    for mod, sig, comment in con_rows:
        sig_clean = re.sub(r'<[^>]+>', '', sig).strip()
        comment_clean = re.sub(r'<[^>]+>', '', comment).strip()
        if 'Constructor' in sig_clean or (sig_clean and '(' in sig_clean):
            constructors.append(f"- `{sig_clean}` — {comment_clean[:120]}")
    
    # Extract field summary
    fields = []
    field_rows = re.findall(
        r'<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>',
        text, re.DOTALL
    )
    for mod, sig, comment in field_rows:
        sig_clean = re.sub(r'<[^>]+>', '', sig).strip()
        comment_clean = re.sub(r'<[^>]+>', '', comment).strip()
        if ('static' in mod or 'final' in mod) and sig_clean:
            fields.append(f"- `{sig_clean}` — {comment_clean[:120]}")
    
    # Build markdown
    lines = [
        "---",
        "type: javadoc",
        "tags: [iiq85, javadoc, api]",
        f"source: web/doc/javadoc/{html_path.relative_to(JAVADOC_SRC).as_posix()}",
        f"ingested: {datetime.now(tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "---",
        "",
        f"# {title}",
        "",
        f"**Package:** `{html_path.relative_to(JAVADOC_SRC).parent.as_posix().replace('/', '.')}`",
        "",
    ]
    
    if desc:
        lines.append("## Description")
        lines.append("")
        lines.append(desc)
        lines.append("")
    
    if fields:
        lines.append("## Fields")
        lines.append("")
        lines.extend(fields)
        lines.append("")
    
    if constructors:
        lines.append("## Constructors")
        lines.append("")
        lines.extend(constructors)
        lines.append("")
    
    if methods:
        lines.append("## Methods")
        lines.append("")
        lines.extend(methods)
        lines.append("")
    
    return "\n".join(lines)


def process_javadoc(html_rel: str, md_name: str, *, force: bool = False) -> tuple[bool, str]:
    """Convert one javadoc HTML -> .md in iiq-reference/javadocs/."""
    html_path = JAVADOC_SRC / html_rel
    if not html_path.exists():
        return (False, f"not found: {html_path}")
    
    md_path = JAVADOCS / md_name
    if md_path.exists() and not force:
        return (False, "already exists")
    
    content = html_to_md(html_path)
    if len(content) < 200:
        return (False, f"too short: {len(content)} chars")
    
    md_path.parent.mkdir(parents=True, exist_ok=True)
    if md_path.exists() and md_path.read_text() == content:
        return (False, "unchanged")
    
    md_path.write_text(content, encoding="utf-8")
    return (True, "created")


# --- Main ---------------------------------------------------------------------

def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    dry_run = mode != "apply"
    
    stats = {"total": 0, "created": 0, "skipped": 0, "errors": 0}
    
    # === Batch A: PDFs ===
    print("=" * 60)
    print("Batch A: IdentityIQ 8.5 PDF Documentation")
    print("=" * 60)
    
    pdfs = sorted(PDF_SRC.glob("*.pdf"))
    for pdf in pdfs:
        stats["total"] += 1
        rel = pdf.relative_to(PROJECT)
        
        if dry_run:
            print(f"  [pdf] {rel.as_posix()}")
            continue
        
        changed, reason = process_pdf(pdf)
        if changed:
            stats["created"] += 1
            print(f"  + {rel.as_posix()}")
        elif "exists" in reason:
            stats["skipped"] += 1
        else:
            stats["errors"] += 1
            print(f"  ! {rel.as_posix()}: {reason}")
    
    # === Batch B: Javadoc ===
    print()
    print("=" * 60)
    print("Batch B: Key Javadoc Classes")
    print("=" * 60)
    
    for html_rel, md_name in KEY_JAVADOC_CLASSES.items():
        stats["total"] += 1
        if dry_run:
            print(f"  [java] {html_rel} → {md_name}")
            continue
        
        changed, reason = process_javadoc(html_rel, md_name)
        if changed:
            stats["created"] += 1
            print(f"  + {html_rel} → {md_name}")
        elif "exists" in reason:
            stats["skipped"] += 1
        else:
            stats["errors"] += 1
            print(f"  ! {html_rel}: {reason}")
    
    # === Summary ===
    print()
    print("=" * 60)
    if dry_run:
        print(f"Preview: {stats['total']} files. Run with 'apply' to execute.")
    else:
        print(f"Done: {stats['created']} created, {stats['skipped']} skipped, {stats['errors']} errors")


if __name__ == "__main__":
    main()

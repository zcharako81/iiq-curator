"""Extract individual <Rule> blocks from XML config files into .md files.

Reads any <sailpoint> XML file, finds every <Rule> element, and writes
a markdown file for each into iiq-reference/examples/ with proper frontmatter.

Usage:
    python3 -m iiq_curate.extract_rules <xml_filename>
    # reads from iiq-reference/examples/<xml_filename>, writes .md files there
"""

from __future__ import annotations

import re
import sys
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

# Paths
PROJECT = Path(__file__).resolve().parents[2]
VAULT = PROJECT / "iiq-reference"
EXAMPLES_DIR = VAULT / "examples"


def sanitize_filename(name: str) -> str:
    """Turn a rule name into a safe filesystem fragment."""
    # Remove leading "Example" / prefix (like "PRJ-Rule-") for brevity
    s = name
    s = re.sub(r"^(Example\s+)?(?:\w+?-Rule-)?", "", s)
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-")
    s = s[:60]
    return s if s else "unnamed"


def extract_rules(xml_path: Path) -> list[dict]:
    """Parse the XML and return a list of rule dicts."""
    text = xml_path.read_text(encoding="utf-8")

    # Strip DOCTYPE to avoid parser issues with missing DTD
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text)

    root = ET.fromstring(text)
    rules = []

    for rule_elem in root.iter("Rule"):
        name = rule_elem.get("name", "Unnamed Rule")
        rule_type = rule_elem.get("type", "")
        language = rule_elem.get("language", "beanshell")

        # Description
        desc_elem = rule_elem.find("Description")
        description = (desc_elem.text or "").strip() if desc_elem is not None else ""

        # Signature
        sig_elem = rule_elem.find("Signature")
        sig_text = ""
        if sig_elem is not None:
            sig_lines = [f"**returnType:** {sig_elem.get('returnType', 'void')}"]
            inputs = sig_elem.find("Inputs")
            if inputs is not None:
                args = []
                for arg in inputs.findall("Argument"):
                    arg_name = arg.get("name", "?")
                    arg_type = arg.get("type", "")
                    desc = (arg.text or "").strip()
                    args.append(f"  - `{arg_name}` ({arg_type}) — {desc}")
                if args:
                    sig_lines.append("**Inputs:**")
                    sig_lines.extend(args)
            returns = sig_elem.find("Returns")
            if returns is not None:
                ret_args = []
                for arg in returns.findall("Argument"):
                    arg_name = arg.get("name", "?")
                    desc = (arg.text or "").strip()
                    ret_args.append(f"  - `{arg_name}` — {desc}")
                if ret_args:
                    sig_lines.append("**Returns:**")
                    sig_lines.extend(ret_args)
            sig_text = "\n".join(sig_lines)

        # Source code — grab raw text between <Source> and </Source>
        source_elem = rule_elem.find("Source")
        source_code = ""
        if source_elem is not None:
            # Use raw text to preserve CDATA content correctly
            raw = source_elem.text or ""
            source_code = raw.strip()

        # Generate a stable fingerprint
        fingerprint = hashlib.sha256(source_code.encode("utf-8")).hexdigest()[:8]

        rules.append({
            "name": name,
            "rule_type": rule_type,
            "language": language,
            "description": description,
            "signature": sig_text,
            "source_code": source_code,
            "fingerprint": fingerprint,
        })

    return rules


def render_markdown(rule: dict) -> str:
    """Render a single rule as a markdown file with frontmatter."""
    now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = rule["source_code"].splitlines()
    slug = sanitize_filename(rule["name"])

    frontmatter = f"""---
type: example
tags:
  - {rule['rule_type'].lower() or 'rule'}
  - beanshell
  - examplerules
source: examples/examplerules.xml
size_lines: {len(lines)}
size_chars: {len(rule['source_code'])}
fingerprint: {rule['fingerprint']}
last_indexed: '{now}'
rule_type: {rule['rule_type']}
language: {rule['language']}
---

# {rule['name']}

**Type:** `{rule['rule_type']}` · **Language:** {rule['language']}

"""

    if rule["description"]:
        frontmatter += f"{rule['description']}\n\n"

    if rule["signature"]:
        frontmatter += f"## Signature\n\n{rule['signature']}\n\n"

    if rule["source_code"]:
        frontmatter += f"## Source\n\n```java\n{rule['source_code']}\n```\n"

    return frontmatter


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 -m iiq_curate.extract_rules <xml_filename>")
        print("  Reads from iiq-reference/examples/<xml_filename>")
        sys.exit(1)

    xml_filename = sys.argv[1]
    xml_path = EXAMPLES_DIR / xml_filename

    if not xml_path.exists():
        print(f"File not found: {xml_path}")
        sys.exit(1)

    rules = extract_rules(xml_path)
    if not rules:
        print(f"No <Rule> elements found in {xml_filename}")
        return

    print(f"Found {len(rules)} rules in {xml_filename}\n")

    written = []
    skipped = []
    for rule in rules:
        slug = sanitize_filename(rule["name"])
        filename = f"Rule-{rule['rule_type']}-{slug}.md"
        path = EXAMPLES_DIR / filename

        # Skip if already exists
        if path.exists():
            skipped.append(filename)
            continue

        content = render_markdown(rule)
        path.write_text(content, encoding="utf-8")
        written.append(filename)
        lines = rule["source_code"].splitlines()
        print(f"  ✓  {filename}  ({len(lines)} lines)")

    if skipped:
        print(f"\n⏭  Skipped (already exist): {len(skipped)}")
    print(f"✅ Written: {len(written)} new files")
    print(f"📊 Total:   {len(rules)} rules in {xml_filename}")


if __name__ == "__main__":
    main()

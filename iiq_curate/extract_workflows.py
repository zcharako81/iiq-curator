"""Extract individual <Workflow> blocks from XML config files into .md files.

Reads any <sailpoint> XML file containing <Workflow> elements, and writes
a markdown file for each into iiq-reference/examples/ with proper frontmatter.

Usage:
    python3 -m iiq_curate.extract_workflows <xml_filename>
    # reads from iiq-reference/examples/<xml_filename>, writes .md files there
"""

from __future__ import annotations

import re
import sys
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

PROJECT = Path(__file__).resolve().parents[2]
VAULT = PROJECT / "iiq-reference"
EXAMPLES_DIR = VAULT / "examples"

# Namespace-like prefixes to strip from type values
TYPE_CLEANUP_RE = re.compile(r"^sailpoint\.object\.|^java\.util\.|^java\.lang\.")


def sanitize_filename(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-")
    s = s[:60]
    return s if s else "unnamed"


def clean_type(t: str | None) -> str:
    if not t:
        return ""
    return TYPE_CLEANUP_RE.sub("", t)


def extract_text(elem: ET.Element | None, tag: str) -> str:
    if elem is None:
        return ""
    child = elem.find(tag)
    if child is not None and child.text:
        return child.text.strip()
    return ""


def extract_steps(workflow_elem: ET.Element) -> list[dict]:
    """Extract a summary of each <Step> in the workflow."""
    steps = []
    for step in workflow_elem.iter("Step"):
        name = step.get("name", "?")
        step_type = step.get("type", "")
        step_id = step.get("id", "")
        args = []
        for arg in step.findall("Arg"):
            arg_name = arg.get("name", "")
            arg_value = arg.text.strip() if arg.text else ""
            if arg_value and len(arg_value) > 120:
                arg_value = arg_value[:120] + "..."
            if arg_name:
                args.append(f"{arg_name}={arg_value}")
        steps.append({
            "name": name,
            "type": step_type,
            "id": step_id,
            "arg_summary": "; ".join(args[:8]),
            "total_args": len(args),
        })
    return steps


def extract_variables(workflow_elem: ET.Element) -> list[dict]:
    """Extract <Variable> declarations."""
    variables = []
    for var in workflow_elem.findall("Variable"):
        name = var.get("name", "?")
        is_input = var.get("input", "false") == "true"
        initializer = var.get("initializer", "")
        desc = extract_text(var, "Description")
        variables.append({
            "name": name,
            "input": is_input,
            "initializer": initializer,
            "description": desc,
        })
    return variables


def extract_workflows(xml_path: Path) -> list[dict]:
    """Parse the XML and return a list of workflow dicts."""
    text = xml_path.read_text(encoding="utf-8")
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text)
    root = ET.fromstring(text)

    workflows = []
    for wf in root.iter("Workflow"):
        name = wf.get("name", "Unnamed Workflow")
        wf_type = wf.get("type", "")
        handler = wf.get("handler", "")
        config_form = wf.get("configForm", "")
        task_type = wf.get("taskType", "")
        libraries = wf.get("libraries", "")

        description = extract_text(wf, "Description")

        variables = extract_variables(wf)
        steps = extract_steps(wf)

        # Generate stable fingerprint
        fp_input = name + wf_type + str(len(steps)) + description[:100]
        fingerprint = hashlib.sha256(fp_input.encode("utf-8")).hexdigest()[:8]

        # Source is too complex to store inline; store step count as size
        workflows.append({
            "name": name,
            "type": wf_type,
            "handler": handler,
            "config_form": config_form,
            "task_type": task_type,
            "libraries": libraries,
            "description": description,
            "variables": variables,
            "steps": steps,
            "fingerprint": fingerprint,
            "step_count": len(steps),
            "var_count": len(variables),
        })

    return workflows


def render_markdown(wf: dict, source_filename: str = "") -> str:
    """Render a single workflow as a markdown file with frontmatter."""
    now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    slug = sanitize_filename(wf["name"])

    tags = ["workflow", wf["type"].lower()] if wf["type"] else ["workflow"]
    tags.append("beanshell")

    # Build the step list as a compact summary
    step_lines = []
    for i, s in enumerate(wf["steps"], 1):
        type_str = f" ({s['type']})" if s["type"] else ""
        step_lines.append(f"{i}. **{s['name']}**{type_str}")
        if s["arg_summary"]:
            step_lines.append(f"   - Args: {s['arg_summary']}")

    steps_md = "\n".join(step_lines) if step_lines else "*No steps defined*"

    # Build the variable table
    var_lines = []
    for v in wf["variables"]:
        direction = "input" if v["input"] else "internal"
        init_str = f" = {v['initializer']}" if v["initializer"] else ""
        var_lines.append(f"| `{v['name']}` | {direction} | {v['description'][:100]}{init_str} |")

    vars_md = "\n".join(var_lines) if var_lines else "*No variables defined*"

    desc = wf["description"] if wf["description"] else "*No description*"

    return f"""---
type: example
tags:
  - {'\n  - '.join(tags)}
  - workflow
source: examples/{source_filename}
size_lines: {wf['step_count']}
size_chars: {sum(len(s['name']) + len(s['type']) for s in wf['steps'])}
fingerprint: {wf['fingerprint']}
last_indexed: '{now}'
workflow_type: {wf['type'] or 'unknown'}
handler: {wf['handler'] or 'default'}
---

# {wf['name']}

**Type:** `{wf['type'] or 'unspecified'}` · **Handler:** `{wf['handler'] or 'default'}`

{desc}

## Variables

| Name | Direction | Description |
|---|---|---|
{vars_md}

## Steps ({wf['step_count']})

{steps_md}
"""


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 -m iiq_curate.extract_workflows <xml_filename>")
        sys.exit(1)

    xml_filename = sys.argv[1]
    xml_path = EXAMPLES_DIR / xml_filename

    if not xml_path.exists():
        print(f"File not found: {xml_path}")
        sys.exit(1)

    workflows = extract_workflows(xml_path)
    if not workflows:
        print(f"No <Workflow> elements found in {xml_filename}")
        return

    print(f"Found {len(workflows)} workflows in {xml_filename}\n")

    written = []
    skipped = []
    for wf in workflows:
        slug = sanitize_filename(wf["name"])
        filename = f"Workflow-{wf['type'] or 'unspecified'}-{slug}.md"
        path = EXAMPLES_DIR / filename

        if path.exists():
            skipped.append(filename)
            continue

        # Inject the path reference for the source field
        wf["_source_file"] = xml_filename

        content = render_markdown(wf, source_filename=xml_filename)
        path.write_text(content, encoding="utf-8")
        written.append(filename)
        print(f"  ✓  {filename}  ({wf['step_count']} steps)")

    if skipped:
        print(f"\n⏭  Skipped (already exist): {len(skipped)}")
    print(f"✅ Written: {len(written)} new files")
    print(f"📊 Total:   {len(workflows)} workflows in {xml_filename}")


if __name__ == "__main__":
    main()

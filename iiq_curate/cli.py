"""`iiq-curate` CLI entry point.

Subcommands:
  health        — vault health report (text or JSON)
  lint          — AGENTS.md conformance (text or JSON)
  query         — hybrid retrieval over the vault
  reindex       — re-embed changed files
  patterns      — detect snippet / blueprint / gotcha candidates
  curate        — session-end ritual (proposal diff)
  generate      — write Obsidian Bases + JSON Canvas
  frontmatter   — idempotent YAML frontmatter pass
  status        — show embedding backend + vault summary

All subcommands accept `--json` to emit machine-readable output.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable

import click
import numpy as np

from iiq_curate import (
    config,
    curate as curate_mod,
    embed,
    frontmatter_pass,
    generate as generate_mod,
    health as health_mod,
    index as index_mod,
    lint as lint_mod,
    patterns as patterns_mod,
    query as query_mod,
    retrieve,
)


def _print(text: str, *, json_output: bool, json_obj=None) -> None:
    if json_output:
        if json_obj is not None:
            click.echo(json.dumps(json_obj, indent=2, default=str))
        else:
            click.echo(json.dumps({"output": text}, indent=2))
    else:
        click.echo(text)


# --- shared options -----------------------------------------------------------


def _json_flag() -> Callable:
    return click.option("--json", "json_output", is_flag=True, help="Emit machine-readable JSON.")


# --- commands -----------------------------------------------------------------


@click.group()
@click.version_option(package_name="iiq-curator")
@click.option("--vault", "vault_root", envvar="IIQ_CURATOR_VAULT",
              help="Path to the iiq-reference vault root. Overrides discovery chain.")
@click.pass_context
def cli(ctx: click.Context, vault_root: str | None) -> None:
    """Custodian + RAG query layer for the iiq-reference Obsidian vault.

    The vault root is resolved via (first wins):
      1. --vault flag
      2. $IIQ_CURATOR_VAULT environment variable
      3. ~/.config/iiq-curator/config.toml → vault_root
      4. .iiq-curator-vault marker file (walks up from CWD)
      5. <project>/iiq-reference (legacy fallback)
    """
    config.configure(vault_root)
    ctx.ensure_object(dict)
    ctx.obj["vault_root"] = str(config.VAULT_ROOT)


@cli.command("status")
@_json_flag()
def cmd_status(json_output: bool) -> None:
    """Show embedding backend + vault summary."""
    status = embed.status()
    vault_index = index_mod.VaultIndex()
    summary = {
        "embedding": status,
        "vault_root": str(config.VAULT_ROOT),
        "md_files": len(vault_index),
        "model_key": vault_index.model.model_key,
        "model_dims": vault_index.model.dims,
        "min_chars": vault_index.settings.min_chars,
    }
    if json_output:
        click.echo(json.dumps(summary, indent=2))
        return
    lines = [
        f"Vault: {summary['vault_root']}",
        f"  .md files:    {summary['md_files']}",
        f"  model:        {summary['model_key']} ({summary['model_dims']} dims)",
        f"  min_chars:    {summary['min_chars']}",
        "",
        "Embedding backend:",
        f"  available:    {status.get('available')}",
        f"  backend:      {status.get('backend')}",
        f"  model_key:    {status.get('model_key')}",
    ]
    if status.get("note"):
        lines.append(f"  note:         {status.get('note')}")
    click.echo("\n".join(lines))


@cli.command("health")
@_json_flag()
def cmd_health(json_output: bool) -> None:
    """Print a vault health report."""
    report = health_mod.build()
    if json_output:
        click.echo(report.to_json())
    else:
        click.echo(health_mod.render_text(report))


@cli.command("lint")
@click.option("--rule", "rules", multiple=True, help="Limit to specific rule tags (logger, log-prefix, java8, naming, frontmatter).")
@_json_flag()
def cmd_lint(rules: tuple[str, ...], json_output: bool) -> None:
    """Lint all rules and examples against AGENTS.md."""
    vault_index = index_mod.VaultIndex()
    findings = lint_mod.lint_vault(vault_index, rules=rules)
    if json_output:
        click.echo(json.dumps({
            "summary": lint_mod.render_summary(findings),
            "findings": [f.to_dict() for f in findings],
        }, indent=2))
    else:
        click.echo(lint_mod.render_text(findings))
    # Exit non-zero on errors
    if any(f.severity.value == "error" for f in findings):
        sys.exit(1)


@cli.command("query")
@click.argument("question", nargs=-1, required=True)
@click.option("--top-k", default=8, show_default=True, help="Number of chunks to return.")
@click.option("--w-vector", default=0.7, show_default=True, help="Vector channel weight.")
@click.option("--w-bm25", default=0.3, show_default=True, help="BM25 channel weight.")
@click.option("--no-real-embeddings", is_flag=True, help="Skip real embedding model; force TF-IDF fallback.")
@click.option("--format", "fmt", type=click.Choice(["text", "json", "md"]), default="text", show_default=True)
def cmd_query(
    question: tuple[str, ...],
    top_k: int,
    w_vector: float,
    w_bm25: float,
    no_real_embeddings: bool,
    fmt: str,
) -> None:
    """Hybrid retrieval over the vault. Example: iiq-curate query "how do I bulk-provision identities?" """
    q = " ".join(question).strip()
    if not q:
        raise click.UsageError("Query is required.")
    output = query_mod.run(
        q,
        top_k=top_k,
        w_vector=w_vector,
        w_bm25=w_bm25,
        use_real_embeddings=not no_real_embeddings,
        fmt=fmt,
    )
    click.echo(output)


@cli.command("reindex")
@click.option("--apply", "do_apply", is_flag=True, help="Actually re-embed and write .ajson files (default: preview only).")
@click.option("--only", multiple=True, help="Limit to specific files (relative paths).")
def cmd_reindex(do_apply: bool, only: tuple[str, ...]) -> None:
    """Re-embed changed files. Without --apply prints a preview."""
    vault_index = index_mod.VaultIndex()
    status = embed.status()
    needs = [entry for entry in vault_index if entry.needs_reindex]
    if only:
        only_set = set(only)
        needs = [e for e in needs if e.doc.rel_path in only_set]
    if not needs:
        click.echo("Cache is fresh for all files. Nothing to re-embed.")
        return
    click.echo(f"{len(needs)} file(s) need re-indexing:")
    for entry in needs[:20]:
        click.echo(f"  - {entry.doc.rel_path}")
    if len(needs) > 20:
        click.echo(f"  ... {len(needs) - 20} more")
    if not status.get("available"):
        click.echo("")
        click.echo(
            "Embedding backend not available. Install with: "
            "`python3 -m pip install --user --break-system-packages -e \"[embed]\"`"
        )
        click.echo("(Falling back to: cache marked stale; no re-embed performed.)")
        return
    if not do_apply:
        click.echo("")
        click.echo("Dry run. Re-run with --apply to actually re-embed and write .ajson files.")
        return
    # Real apply path
    from iiq_curate import embed as _embed, index as _index
    for entry in needs:
        text = entry.doc.text
        # Concatenate section texts for block embeddings
        block_inputs: list[tuple[list[str], str, int, int]] = []
        for sec in entry.doc.sections:
            block_inputs.append(([sec.heading], sec.text, sec.start_line, sec.end_line))
        # Embed
        try:
            vecs = _embed.embed_documents([b[1] for b in block_inputs])
            src_vec = _embed.embed_query(text)
        except Exception as e:
            click.echo(f"  ! {entry.doc.rel_path}: embed failed: {e}")
            continue
        if vecs is None or src_vec is None:
            click.echo(f"  ! {entry.doc.rel_path}: embed returned None")
            continue
        # Build block_vecs list
        block_vecs: list[tuple[list[str], np.ndarray, int, int]] = []
        for (heading_path, _body, start, end), vec in zip(block_inputs, vecs):
            block_vecs.append((heading_path, vec, start, end))
        # Compute content hash from the RAW FILE BYTES so it matches what
        # VaultIndex.file_hash() returns and the freshness check passes.
        file_hash = _index.file_hash(entry.doc.path)
        # Write
        new_text = _embed.write_block_entries(
            entry.doc.rel_path,
            src_vec,
            block_vecs,
            text=text,
            content_hash=file_hash,
            model_key=vault_index.model.model_key,
        )
        entry.ajson_path.parent.mkdir(parents=True, exist_ok=True)
        entry.ajson_path.write_text(new_text, encoding="utf-8")
        click.echo(f"  + {entry.doc.rel_path}  ({len(block_vecs)} blocks)")
    click.echo("Re-index complete.")


@cli.command("patterns")
@click.option("--write", "do_write", is_flag=True, help="Write a proposal file under learned-patterns/_proposals/.")
@_json_flag()
def cmd_patterns(do_write: bool, json_output: bool) -> None:
    """Detect new pattern / snippet / blueprint / gotcha candidates."""
    vault_index = index_mod.VaultIndex()
    proposal = patterns_mod.build_proposal(vault_index)
    if do_write and proposal.has_candidates():
        path = patterns_mod.write_proposal(proposal)
        click.echo(f"Proposal written: {path.relative_to(config.VAULT_ROOT)}")
        click.echo("")
    if json_output:
        click.echo(json.dumps({
            "summary": proposal.summary,
            "snippets": [
                {"fingerprint": c.fingerprint, "used_in_count": c.used_in_count, "occurrences": c.occurrences}
                for c in proposal.candidates
            ],
            "blueprints": [
                {"api_class": b.api_class, "javadoc_file": b.javadoc_file, "reason": b.reason}
                for b in proposal.blueprints
            ],
            "gotchas": [{"source_file": g.source_file, "error_text": g.error_text} for g in proposal.gotchas],
        }, indent=2))
        return
    click.echo(patterns_mod.render_text_summary(proposal))
    if not do_write and proposal.has_candidates():
        click.echo("")
        click.echo("Re-run with --write to emit a proposal file.")


@cli.command("curate")
@click.option("--dry-run", is_flag=True, help="Print the summary without writing a proposal file.")
def cmd_curate(dry_run: bool) -> None:
    """Session-end ritual: diff the vault vs the last proposal."""
    summary = curate_mod.curate(write=not dry_run)
    click.echo(curate_mod.render_text(summary))


@cli.command("generate")
def cmd_generate() -> None:
    """Generate Obsidian Bases + JSON Canvas into _curator/."""
    results = generate_mod.generate_all()
    click.echo(generate_mod.render_text(results))


@cli.command("frontmatter")
@click.option("--apply", "do_apply", is_flag=True, help="Write the proposed frontmatter to disk.")
@click.option("--limit", default=10, show_default=True, help="Max files to list per section in the preview.")
@_json_flag()
def cmd_frontmatter(do_apply: bool, limit: int, json_output: bool) -> None:
    """Idempotent frontmatter pass: ensure every .md has the canonical YAML frontmatter."""
    plans = frontmatter_pass.plan()
    if json_output:
        click.echo(json.dumps({
            "creates": [p.to_dict() for p in plans if p.status == "create"],
            "updates": [p.to_dict() for p in plans if p.status == "update"],
            "noops": [p.rel_path for p in plans if p.status == "noop"],
        }, indent=2))
        return
    click.echo(frontmatter_pass.render_text(plans, limit=limit))
    if do_apply:
        changed = frontmatter_pass.apply(plans)
        click.echo("")
        click.echo(f"Wrote frontmatter to {changed} file(s).")
    else:
        click.echo("")
        click.echo("Dry run. Re-run with --apply to write.")


if __name__ == "__main__":
    cli()

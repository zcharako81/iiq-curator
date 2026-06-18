# iiq-curator

A custodian + RAG query layer for SailPoint IdentityIQ knowledge bases stored
as Obsidian vaults (`iiq-reference/`). Ships with a Python CLI (`iiq-curate`)
and an OpenCode subagent (`iiq-curator`).

## Install

```bash
cd iiq-curator
python3 -m pip install --user --break-system-packages -e .
```

Optional (for re-indexing):

```bash
python3 -m pip install --user --break-system-packages -e ".[embed]"
```

## Quickstart

```bash
# Check vault health
iiq-curate health

# Lint all rules against AGENTS.md
iiq-curate lint

# Query the vault
iiq-curate query "how do I bulk-provision identities?"

# Re-index (only re-embeds changed files)
iiq-curate reindex

# Detect new patterns
iiq-curate patterns

# Session-end ritual: diff examples vs patterns, emit write-back proposals
iiq-curate curate

# Generate Obsidian Bases + JSON Canvas
iiq-curate generate

# Add YAML frontmatter to all .md files (preview first)
iiq-curate frontmatter
iiq-curate frontmatter --apply
```

See `PLAN.md` for the architecture and `iiq-curate <command> --help` for command details.

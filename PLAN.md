# iiq-curator — Plan

**Status:** v1 in progress
**Owner:** iiq-curator (OpenCode subagent)
**Vault:** `iiq-reference/` (16MB Obsidian vault, 33 .md files, 14 .xml examples, 35 .ajson embedding cache)

---

## Goal

Turn `iiq-reference/` into a **fully RAG-queryable, lint-enforced, auto-curating** knowledge base, and ship a new OpenCode subagent (`iiq-curator`) that owns its lifecycle.

## Architecture

```
                   iiq-curator (OpenCode subagent)
                          │
                          │   bash + read
                          ▼
                  iiq-curate (Python CLI)
                  ┌────┴────┬─────────┬──────────┬──────────┬──────────┐
                  ▼         ▼         ▼          ▼          ▼          ▼
                health    lint     query     reindex    patterns   generate
                                                          curate
                          │         │
                          │         │   hybrid: vector (.smart-env) + BM25 (raw .md)
                          ▼         ▼
                       index.py ───┘
                          │
                          ▼
                    iiq-reference/
                    ├── blueprints/        (XML_<Type>.md)
                    ├── examples/          (<Type>-<name>.xml)
                    ├── javadocs/          (<JavaClass>.md)
                    ├── learned-patterns/  (rule-patterns.md, gotchas.md)
                    ├── snippets/          (snippets.md)
                    └── .smart-env/
                        ├── smart_env.json
                        └── multi/*.ajson      ← read by index.py
```

## Subcommands (v1)

| Command | What it does | Reads | Writes |
|---|---|---|---|
| `status` | Shows current embedding backend, vault path, indexed/changed file counts, and adapter state | .ajson, config | — |
| `health` | Reports frontmatter coverage, cache freshness, lint surface, broken refs | .md, .ajson | — |
| `lint` | Enforces AGENTS.md: custom logger, naming prefix (e.g. `PRJ-*`), no Java 9+ syntax, `[CUSTOM LOG]` prefix | .md, .xml | — |
| `query` | Hybrid retrieval: cosine over `.ajson` vectors + BM25 over raw `.md` text, returns cited chunks | .md, .ajson | — |
| `reindex` | Re-embeds changed files via `sentence-transformers` (or marks stale if model unavailable) | .md, .ajson | .ajson |
| `patterns` | Detects repeated boilerplate (snippet candidate), missing blueprints, gotchas. Emits **proposal** file (never auto-applies) | .xml, .md | `learned-patterns/_proposals/*.md` |
| `curate` | Session-end ritual: diffs recent examples vs existing patterns, produces write-back proposal list | .xml, .md, _proposals | `learned-patterns/_proposals/session-<ts>.md` |
| `generate` | Produces Obsidian Bases (`.base`) for patterns/snippets/gotchas + JSON Canvas knowledge map of blueprints | .md | `iiq-reference/_curator/*.base`, `*.canvas` |
| `frontmatter` | Idempotent one-shot: add YAML frontmatter to all .md files (preview by default, apply with `--apply`) | .md | .md |

## Frontmatter schema

```yaml
---
type: blueprint | javadoc | pattern | gotcha | snippet | example
tags: [string, ...]
source: relative/path/from/vault
size_lines: 81
size_chars: 3798
last_indexed: 2026-06-15T11:04:00Z
indexed_hash: c3tc8            # matches .ajson last_embed.hash
used_in_count: 0               # only meaningful for snippets
graduation_status: draft | promoted | graduated
---
```

## Key design decisions

1. **Extend Smart Connections, don't replace it.** Read existing `.ajson` vectors directly. The `reindex` command uses the same `TaylorAI/bge-micro-v2` model so output stays compatible.
2. **Retrieval-only query (no local LLM).** The LLM doing the asking is the generator. We just return top-k cited chunks. Ollama is not running on this machine anyway.
3. **Never auto-write to `learned-patterns/` or `snippets/`.** All curation writes go to `_proposals/` for human review. Promotions require explicit `--apply` after the human reads the proposal.
4. **Idempotent frontmatter pass.** Existing files get frontmatter only if missing or with `last_indexed` older than source mtime.
5. **Graceful degradation.** If `sentence-transformers` is not installed, `reindex` reports which files need re-embed but doesn't fail.
6. **Local-first.** Everything runs against the local vault, no network, no external services.

## Dependencies

Required: `click`, `numpy`, `rank-bm25`, `pyyaml`, `httpx` (already installed)
Optional: `sentence-transformers` (only for `reindex`; defer to v1.1)

## File layout

```
iiq-curator/
  pyproject.toml
  README.md
  PLAN.md                     ← this file
  LICENSE                     ← MIT
  iiq_curate/                 ← Python package (core library)
    __init__.py
    __main__.py
    cli.py                    ← entry point
    config.py                 ← paths, constants
    index.py                  ← .ajson + .md readers
    frontmatter.py            ← YAML I/O
    lint.py                   ← AGENTS.md rules
    health.py                 ← health report
    retrieve.py               ← hybrid vector + BM25
    embed.py                  ← transformers wrapper
    query.py                  ← query CLI handler
    patterns.py               ← pattern detection
    curate.py                 ← session-end ritual
    generate.py               ← Bases + Canvas
    frontmatter_pass.py       ← idempotent script
  scripts/                    ← Standalone helper scripts (ingestion, extraction)
    _phase2.py
    extract_rules.py
    extract_workflows.py
    generate_javadocs.py
```

## Out of scope (v1)

- Embedding model switching / Ollama embedding endpoint
- Cross-vault RAG (multi-vault search)
- Web UI / browser plugin
- Auto-application of pattern promotions (always human-reviewed in v1)
- A `iiq-test`-style unit test suite (manual verification only in v1; tests in v1.1)

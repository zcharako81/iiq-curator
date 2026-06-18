"""`iiq-curate query` CLI handler.

Wraps `iiq_curate.retrieve.query` and renders results as either text or JSON.
The default is text (human-readable) for use in terminals. JSON is for piping
into jq or feeding into the OpenCode subagent.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Optional

from iiq_curate import embed, index, retrieve


def run(
    question: str,
    *,
    top_k: int = 8,
    w_vector: float = 0.7,
    w_bm25: float = 0.3,
    use_real_embeddings: bool = True,
    fmt: str = "text",
) -> str:
    vault_index = index.VaultIndex()
    result = retrieve.query(
        vault_index,
        question,
        top_k=top_k,
        w_vector=w_vector,
        w_bm25=w_bm25,
        use_real_embeddings=use_real_embeddings,
    )
    if fmt == "json":
        return json.dumps(result.to_dict(), indent=2)
    if fmt == "md":
        return _render_markdown(result)
    return retrieve.render_text(result)


def _render_markdown(result: retrieve.RetrievalResult) -> str:
    """Render as a markdown report with citations."""
    lines: list[str] = []
    lines.append(f"# Query: {result.query}")
    lines.append("")
    lines.append(
        f"_Channels: vector={result.channel_used.get('vector')}, "
        f"bm25={result.channel_used.get('bm25')}, "
        f"real_embeddings={result.channel_used.get('real_embeddings')}_"
    )
    lines.append("")
    if not result.chunks:
        lines.append("_No results._")
        return "\n".join(lines)
    for i, c in enumerate(result.chunks, start=1):
        section = " > ".join(c.section_path) if c.section_path else c.section_heading
        lines.append(f"## {i}. `{c.file}` — {section}")
        lines.append("")
        lines.append(f"Score: **{c.score_combined:.3f}** (vec={c.score_vector:.3f}, bm25={c.score_bm25:.3f})")
        if c.match_terms:
            lines.append(f"Matched terms: `{', '.join(c.match_terms)}`")
        lines.append("")
        lines.append("> " + c.snippet.replace("\n", "\n> "))
        lines.append("")
    return "\n".join(lines)

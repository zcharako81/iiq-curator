"""Hybrid retrieval over the iiq-reference vault.

Strategy:
  1. **Vector channel** — if a real embedding model is available (via
     `iiq_curate.embed.embed_query`), embed the query and compute cosine
     similarity against every source-level vector read from `.ajson`.
  2. **BM25 channel** — tokenize every .md file's body, build a BM25 index,
     score the query.
  3. **Block-level bonus** — when vector embeddings exist for individual
     blocks, score blocks within top files.

The two channels are combined with weights (default 0.7 vector / 0.3 BM25).
If only one channel is available, the other gets weight 0 and the available
channel's scores are used directly (rescaled to 0..1).

When no real embedding model is loadable, we fall back to a **TF-IDF cosine**
channel that approximates semantic search via term-overlap statistics. It
uses the same cosine math, just with TF-IDF vectors instead of neural
embeddings. Output quality is lower, but the system stays functional and
upgrades transparently when a real model is installed.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from rank_bm25 import BM25Okapi

from iiq_curate import config, embed, index

# --- Tokenisation -------------------------------------------------------------


_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")


def tokenize(text: str) -> list[str]:
    """Simple whitespace + identifier tokenizer. Lowercases, drops punctuation,
    keeps CamelCase identifiers intact, splits on underscores."""
    return [t.lower() for t in _TOKEN_RE.findall(text)]


# --- Scoring data classes -----------------------------------------------------


@dataclass
class ScoredChunk:
    file: str
    section_heading: str
    section_path: list[str]               # H1, H2, ...
    score_vector: float = 0.0
    score_bm25: float = 0.0
    score_combined: float = 0.0
    snippet: str = ""
    match_terms: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "section": " > ".join(self.section_path) if self.section_path else self.section_heading,
            "score_vector": round(self.score_vector, 4),
            "score_bm25": round(self.score_bm25, 4),
            "score_combined": round(self.score_combined, 4),
            "match_terms": self.match_terms,
            "snippet": self.snippet,
        }


# --- TF-IDF fallback "vector" channel -----------------------------------------


class TfIdfIndex:
    """Minimal TF-IDF index. Stores (term -> idf), and per-doc term-frequency
    vectors. Cosine similarity is computed in numpy."""

    def __init__(self) -> None:
        self.idf: dict[str, float] = {}
        self.doc_vectors: dict[str, np.ndarray] = {}  # rel_path -> normalized vector
        self.doc_tokens: dict[str, list[str]] = {}
        self.term_index: dict[str, int] = {}
        self._built = False

    def add(self, rel_path: str, text: str) -> None:
        toks = tokenize(text)
        self.doc_tokens[rel_path] = toks

    def build(self) -> None:
        # Document frequency
        df: Counter[str] = Counter()
        for toks in self.doc_tokens.values():
            for term in set(toks):
                df[term] += 1
        n = len(self.doc_tokens) or 1
        self.idf = {term: math.log((1 + n) / (1 + freq)) + 1 for term, freq in df.items()}
        # Build sparse vectors as dicts
        self.term_index = {term: i for i, term in enumerate(sorted(self.idf))}
        dim = len(self.term_index)
        for rel_path, toks in self.doc_tokens.items():
            tf: Counter[str] = Counter(toks)
            vec = np.zeros(dim, dtype=np.float32)
            for term, count in tf.items():
                idx = self.term_index.get(term)
                if idx is not None:
                    vec[idx] = float(count) * self.idf[term]
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            self.doc_vectors[rel_path] = vec
        self._built = True

    def query_vector(self, text: str) -> np.ndarray:
        assert self._built, "TfIdfIndex.build() must be called before query"
        toks = tokenize(text)
        tf: Counter[str] = Counter(toks)
        vec = np.zeros(len(self.term_index), dtype=np.float32)
        for term, count in tf.items():
            idx = self.term_index.get(term)
            if idx is not None:
                vec[idx] = float(count) * self.idf.get(term, 0.0)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec

    def cosine(self, rel_path: str, qvec: np.ndarray) -> float:
        dvec = self.doc_vectors.get(rel_path)
        if dvec is None or dvec.size == 0:
            return 0.0
        return float(np.dot(dvec, qvec))


# --- BM25 ---------------------------------------------------------------------


class BM25Index:
    """Wrapper around rank_bm25.BM25Okapi keyed by rel_path."""

    def __init__(self) -> None:
        self.tokenized: dict[str, list[str]] = {}
        self.paths: list[str] = []
        self.corpus: list[list[str]] = []
        self._bm25: BM25Okapi | None = None

    def add(self, rel_path: str, text: str) -> None:
        self.tokenized[rel_path] = tokenize(text)
        self.paths.append(rel_path)
        self.corpus.append(self.tokenized[rel_path])

    def build(self) -> None:
        self._bm25 = BM25Okapi(self.corpus)

    def query_scores(self, text: str) -> dict[str, float]:
        assert self._bm25 is not None, "BM25Index.build() must be called before query"
        toks = tokenize(text)
        raw = self._bm25.get_scores(toks)
        # Normalize to 0..1
        if raw.size == 0:
            return {}
        max_s = float(raw.max()) if raw.size else 0.0
        if max_s <= 0:
            return {p: 0.0 for p in self.paths}
        return {p: float(s) / max_s for p, s in zip(self.paths, raw)}


# --- Real-embedding vector channel --------------------------------------------


def _read_source_vectors(vault_index: index.VaultIndex) -> dict[str, np.ndarray]:
    """Build a {rel_path: vector} map from .ajson source-level entries.

    For files with multiple blocks, we average block vectors weighted by
    block size (so large sections count more). This is a coarse but effective
    file-level representation.
    """
    out: dict[str, np.ndarray] = {}
    model_key = vault_index.model.model_key
    for entry in vault_index:
        if entry.source_embed:
            embs = entry.source_embed.get("embeddings") or {}
            spec_vec = embs.get(model_key) or next(iter(embs.values()), None)
            if spec_vec and "vec" in spec_vec:
                out[entry.doc.rel_path] = np.asarray(spec_vec["vec"], dtype=np.float32)
                continue
        # Fallback: average block vectors
        block_vecs: list[np.ndarray] = []
        weights: list[int] = []
        for block in entry.block_embeds:
            embs = block.get("embeddings") or {}
            spec_vec = embs.get(model_key) or next(iter(embs.values()), None)
            if spec_vec and "vec" in spec_vec:
                v = np.asarray(spec_vec["vec"], dtype=np.float32)
                block_vecs.append(v)
                weights.append(int(block.get("size", 1)))
        if block_vecs:
            stacked = np.stack(block_vecs, axis=0)
            w = np.asarray(weights, dtype=np.float32)
            w = w / max(w.sum(), 1.0)
            avg = (stacked * w[:, None]).sum(axis=0)
            n = float(np.linalg.norm(avg))
            if n > 0:
                avg /= n
            out[entry.doc.rel_path] = avg
    return out


def _cosine_matrix(query_vec: np.ndarray, doc_vecs: dict[str, np.ndarray]) -> dict[str, float]:
    if not doc_vecs:
        return {}
    paths = list(doc_vecs.keys())
    matrix = np.stack([doc_vecs[p] for p in paths], axis=0)
    # Normalize query if not already
    qn = float(np.linalg.norm(query_vec))
    if qn > 0:
        q = query_vec / qn
    else:
        return {p: 0.0 for p in paths}
    # Docs are assumed already normalized
    sims = matrix @ q
    return {p: float(s) for p, s in zip(paths, sims)}


# --- High-level query ---------------------------------------------------------


@dataclass
class RetrievalResult:
    query: str
    chunks: list[ScoredChunk]
    channel_used: dict[str, bool]
    weights: dict[str, float]

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "channel_used": self.channel_used,
            "weights": self.weights,
            "chunks": [c.to_dict() for c in self.chunks],
        }


def _snippet_for(doc: index.MarkdownDoc, section: index.MarkdownSection, query: str, max_chars: int = 240) -> str:
    """Return a short snippet around the first query-term hit, or the section
    start if no terms are present."""
    body = section.text
    toks = tokenize(query)
    pos = -1
    matched: list[str] = []
    for tok in toks:
        idx = body.lower().find(tok)
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
            matched.append(tok)
    if pos < 0:
        snippet = body[:max_chars].replace("\n", " ").strip()
    else:
        start = max(0, pos - 60)
        end = min(len(body), pos + max_chars - 60)
        snippet = body[start:end].replace("\n", " ").strip()
        if start > 0:
            snippet = "..." + snippet
        if end < len(body):
            snippet = snippet + "..."
    return snippet


def _section_path_for(doc: index.MarkdownDoc, section: index.MarkdownSection) -> list[str]:
    """Build a heading path [H1, H2, ...] leading to `section`."""
    if not doc.sections:
        return [doc.title]
    # Find the H1
    h1 = next((s.heading for s in doc.sections if s.level == 1), doc.title)
    # The section is itself a heading
    if section.level == 1:
        return [section.heading]
    # Find parent H<n-1> whose end_line >= section.start_line
    parents = [s for s in doc.sections if s.level < section.level and s.start_line <= section.start_line]
    parent = parents[-1] if parents else None
    if parent is None:
        return [h1, section.heading]
    return _section_path_for(doc, parent) + [section.heading]


def _bm25_section_scores(vault_index: index.VaultIndex, query: str) -> dict[tuple[str, str], float]:
    """Compute BM25 at section granularity (each section treated as a document)."""
    sections: list[tuple[str, str, str]] = []  # (rel_path, heading, text)
    for entry in vault_index:
        for sec in entry.doc.sections:
            sections.append((entry.doc.rel_path, sec.heading, sec.text))
    if not sections:
        return {}
    corpus_tokens = [tokenize(t) for _, _, t in sections]
    bm25 = BM25Okapi(corpus_tokens)
    raw = bm25.get_scores(tokenize(query))
    if raw.size == 0:
        return {}
    max_s = float(raw.max())
    if max_s <= 0:
        return {(p, h): 0.0 for p, h, _ in sections}
    return {(p, h): float(s) / max_s for (p, h, _), s in zip(sections, raw)}


def _vector_section_scores(
    vault_index: index.VaultIndex,
    query_vec: np.ndarray,
) -> dict[tuple[str, str], float]:
    """Compute cosine at section granularity using block vectors."""
    out: dict[tuple[str, str], float] = {}
    model_key = vault_index.model.model_key
    qn = float(np.linalg.norm(query_vec))
    if qn > 0:
        q = query_vec / qn
    else:
        q = query_vec
    for entry in vault_index:
        for block in entry.block_embeds:
            embs = block.get("embeddings") or {}
            spec_vec = embs.get(model_key) or next(iter(embs.values()), None)
            if not spec_vec:
                continue
            raw_vec = spec_vec.get("vec")
            # Skip blocks with null/empty/missing vector data — common for
            # blocks below the min_chars threshold or for non-embedded parents.
            if not raw_vec or not isinstance(raw_vec, list):
                continue
            v = np.asarray(raw_vec, dtype=np.float32)
            n = float(np.linalg.norm(v))
            if n > 0:
                v = v / n
            sim = float(np.dot(v, q))
            # Block key looks like: "blueprints/XML_Rule.md#H1#H2#{n}"
            key = block.get("key", "")
            heading = key.split("#", 1)[-1] if "#" in key else key
            # Strip trailing #{n}
            if heading.endswith("}") and "{n}" in key.split("#")[-1] if "#" in key else False:
                heading = heading.rsplit("#", 1)[0]
            heading = heading.rsplit("#", 1)[0] if heading.endswith("}") else heading
            out[(entry.doc.rel_path, heading)] = sim
    return out


def query(
    vault_index: index.VaultIndex,
    question: str,
    *,
    top_k: int = 8,
    w_vector: float = 0.7,
    w_bm25: float = 0.3,
    use_real_embeddings: bool = True,
) -> RetrievalResult:
    """Run hybrid retrieval and return the top-k scored chunks."""
    if not question.strip():
        return RetrievalResult(query=question, chunks=[], channel_used={}, weights={})

    # --- Build BM25 section index (always available) -------------------------
    bm25_sec = _bm25_section_scores(vault_index, question)

    # --- Build vector channel -----------------------------------------------
    channel_vector = False
    channel_real = False
    vector_sec: dict[tuple[str, str], float] = {}

    if use_real_embeddings:
        # Try real embeddings first
        try:
            real_q = embed.embed_query(question)
            if real_q is not None:
                vector_sec = _vector_section_scores(vault_index, real_q)
                channel_vector = True
                channel_real = True
        except Exception:
            pass

    if not channel_vector:
        # Fall back to TF-IDF cosine over section texts
        tfidf = TfIdfIndex()
        for entry in vault_index:
            for sec in entry.doc.sections:
                tfidf.add(f"{entry.doc.rel_path}::{sec.heading}", sec.text)
        tfidf.build()
        qvec = tfidf.query_vector(question)
        for entry in vault_index:
            for sec in entry.doc.sections:
                key = f"{entry.doc.rel_path}::{sec.heading}"
                score = tfidf.cosine(key, qvec)
                vector_sec[(entry.doc.rel_path, sec.heading)] = score
        channel_vector = True

    # --- Combine per section ------------------------------------------------
    all_keys = set(bm25_sec) | set(vector_sec)
    if not all_keys:
        return RetrievalResult(
            query=question,
            chunks=[],
            channel_used={"vector": channel_vector, "bm25": True, "real_embeddings": channel_real},
            weights={"vector": w_vector if channel_vector else 0.0, "bm25": w_bm25},
        )

    chunks: list[ScoredChunk] = []
    for rel_path, heading in all_keys:
        doc = vault_index.files[rel_path].doc
        sec = next((s for s in doc.sections if s.heading == heading), None)
        section_path = _section_path_for(doc, sec) if sec else [doc.title]
        snippet = _snippet_for(doc, sec, question) if sec else ""
        sv = vector_sec.get((rel_path, heading), 0.0)
        sb = bm25_sec.get((rel_path, heading), 0.0)
        # Normalize vector to 0..1 (cosine can be negative)
        sv_norm = max(0.0, (sv + 1.0) / 2.0)
        combined = w_vector * sv_norm + w_bm25 * sb
        matched = [t for t in tokenize(question) if t in tokenize(snippet)]
        chunks.append(
            ScoredChunk(
                file=rel_path,
                section_heading=heading,
                section_path=section_path,
                score_vector=sv_norm,
                score_bm25=sb,
                score_combined=combined,
                snippet=snippet,
                match_terms=matched,
            )
        )

    chunks.sort(key=lambda c: c.score_combined, reverse=True)
    return RetrievalResult(
        query=question,
        chunks=chunks[:top_k],
        channel_used={"vector": channel_vector, "bm25": True, "real_embeddings": channel_real},
        weights={"vector": w_vector if channel_vector else 0.0, "bm25": w_bm25},
    )


def render_text(result: RetrievalResult, *, max_snippet: int = 240) -> str:
    if not result.chunks:
        return f"No results for: {result.query!r}"
    lines: list[str] = []
    lines.append(f"Query: {result.query}")
    lines.append(
        f"Channels: vector={result.channel_used.get('vector')}, "
        f"bm25={result.channel_used.get('bm25')}, "
        f"real_embeddings={result.channel_used.get('real_embeddings')}"
    )
    lines.append(
        f"Weights: vector={result.weights.get('vector')}, bm25={result.weights.get('bm25')}"
    )
    lines.append("")
    for i, c in enumerate(result.chunks, start=1):
        section = " > ".join(c.section_path) if c.section_path else c.section_heading
        lines.append(f"#{i}  {c.file}  ::  {section}")
        lines.append(
            f"     score={c.score_combined:.3f}  (vec={c.score_vector:.3f}, bm25={c.score_bm25:.3f})"
        )
        if c.match_terms:
            lines.append(f"     matched: {', '.join(c.match_terms)}")
        snip = c.snippet
        if len(snip) > max_snippet:
            snip = snip[:max_snippet] + "..."
        lines.append(f"     {snip}")
        lines.append("")
    return "\n".join(lines).rstrip()

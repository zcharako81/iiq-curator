"""Embedding model wrapper.

Provides a single entry point `embed_query(text) -> np.ndarray | None`. Returns
None when no real embedding model is available; callers should fall back to
TF-IDF cosine in that case.

The model is loaded lazily and cached. Two backends are supported:

1. **sentence-transformers** (preferred) — uses the same `TaylorAI/bge-micro-v2`
   model Smart Connections uses, ensuring output vectors are directly
   compatible with the existing `.ajson` cache.

2. **ollama** (fallback) — calls a local Ollama endpoint with a BGE-family
   embedding model. Used when sentence-transformers isn't installed but
   Ollama is running.

If neither is available, the function returns None and `retrieve.query` falls
back to TF-IDF cosine. The vault remains fully queryable, just with lower
semantic quality.

Install sentence-transformers with:
    python3 -m pip install --user --break-system-packages sentence-transformers
"""

from __future__ import annotations

import os
from typing import Optional

import numpy as np

from iiq_curate import config, index

DEFAULT_MODEL = "TaylorAI/bge-micro-v2"
DEFAULT_OLLAMA_MODEL = "bge-m3"

# --- Backend selection --------------------------------------------------------

_model = None           # type: ignore[var-annotated]
_model_key: str | None = None
_backend: str | None = None


def _try_load_sentence_transformers(model_key: str):
    """Try to load via sentence-transformers. Returns (model, key) or None."""
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        # Trust remote code is not needed for bge-micro-v2, but allow cache
        m = SentenceTransformer(model_key, cache_folder=os.path.expanduser("~/.cache/iiq-curator/embeddings"))
        return (m, model_key)
    except Exception as e:
        # Print once to stderr-style message; we don't actually have stderr handy
        print(f"[iiq_curate.embed] sentence-transformers load failed: {e}")
        return None


def _try_load_ollama(model_key: str, base_url: str = "http://localhost:11434"):
    """Return a callable that embeds via Ollama HTTP API, or None.

    Checks that Ollama is running AND that the requested model has the
    `embedding` capability (newer Ollama versions). The current Ollama API
    is `POST /api/embed` with `{"model": "...", "input": "..."}` (note:
    `/api/embeddings` was deprecated; the new endpoint is `/api/embed`).
    """
    try:
        import httpx
    except Exception:
        return None
    try:
        r = httpx.get(f"{base_url}/api/tags", timeout=1.0)
        if r.status_code != 200:
            return None
    except Exception:
        return None
    # Check that the model exists and has embedding capability
    try:
        r = httpx.post(f"{base_url}/api/show", json={"name": model_key}, timeout=2.0)
        if r.status_code != 200:
            return None
        info = r.json()
        caps = info.get("capabilities") or []
        if "embedding" not in caps:
            return None
    except Exception:
        return None

    def _embed(text: str) -> np.ndarray:
        r = httpx.post(
            f"{base_url}/api/embed",
            json={"model": model_key, "input": text},
            timeout=30.0,
        )
        r.raise_for_status()
        data = r.json()
        # /api/embed returns {"embeddings": [[...]]} for input arrays
        # or {"embedding": [...]} for single strings depending on version
        if "embeddings" in data:
            vec = np.asarray(data["embeddings"][0], dtype=np.float32)
        else:
            vec = np.asarray(data.get("embedding", []), dtype=np.float32)
        n = float(np.linalg.norm(vec))
        if n > 0:
            vec /= n
        return vec

    class _OllamaWrapper:
        def __init__(self, embed_fn, key):
            self._embed = embed_fn
            self.key = key

        def encode(self, texts, **_kw):
            if isinstance(texts, str):
                return self._embed(texts)
            return np.stack([self._embed(t) for t in texts], axis=0)

    return _OllamaWrapper(_embed, model_key), f"ollama:{model_key}"


def _load_model():
    """Load the best available embedding model. Returns (model, key, backend) or (None, None, None)."""
    global _model, _model_key, _backend
    if _model is not None:
        return _model, _model_key, _backend

    # 1. sentence-transformers
    loaded = _try_load_sentence_transformers(DEFAULT_MODEL)
    if loaded is not None:
        _model, _model_key = loaded
        _backend = "sentence-transformers"
        return _model, _model_key, _backend

    # 2. ollama
    loaded = _try_load_ollama(DEFAULT_OLLAMA_MODEL)
    if loaded is not None:
        _model, _model_key = loaded
        _backend = "ollama"
        return _model, _model_key, _backend

    return None, None, None


def status() -> dict:
    """Return the current embedding backend status (loads on demand)."""
    model, key, backend = _load_model()
    if model is None:
        return {
            "available": False,
            "backend": None,
            "model_key": None,
            "note": "Install `sentence-transformers` for real embeddings; otherwise TF-IDF fallback is used.",
        }
    return {"available": True, "backend": backend, "model_key": key}


def embed_query(text: str) -> Optional[np.ndarray]:
    """Embed a single query. Returns None if no real model is available."""
    model, key, backend = _load_model()
    if model is None:
        return None
    try:
        if backend == "sentence-transformers":
            vec = model.encode([text], normalize_embeddings=True, convert_to_numpy=True)
            arr = np.asarray(vec[0], dtype=np.float32)
        else:  # ollama
            arr = model.encode(text)
        n = float(np.linalg.norm(arr))
        if n > 0:
            arr = arr / n
        return arr
    except Exception as e:
        print(f"[iiq_curate.embed] embed_query failed: {e}")
        return None


def embed_documents(texts: list[str]) -> Optional[np.ndarray]:
    """Embed a batch of documents. Returns None if no real model is available."""
    model, key, backend = _load_model()
    if model is None:
        return None
    try:
        if backend == "sentence-transformers":
            vecs = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
        else:
            vecs = np.stack([model.encode(t) for t in texts], axis=0)
        return np.asarray(vecs, dtype=np.float32)
    except Exception as e:
        print(f"[iiq_curate.embed] embed_documents failed: {e}")
        return None


# --- .ajson writer ------------------------------------------------------------


def write_block_entries(
    rel_path: str,
    source_vec: np.ndarray | None,
    block_vecs: list[tuple[list[str], np.ndarray, int, int]],  # (heading_path, vec, start_line, end_line)
    *,
    text: str,
    content_hash: str | None = None,
    model_key: str = DEFAULT_MODEL,
) -> str:
    """Serialize a fresh .ajson file content for `rel_path`. Returns the full
    text (caller writes it).

    `block_vecs` is a list of (heading_path, vec, start_line, end_line). Sections
    with size < min_chars get empty embeddings per the Smart Connections
    convention.

    `content_hash` should be a 6-char hex prefix of SHA-256 over the FILE
    bytes (not the body text), so that the freshness check in VaultIndex
    matches what `iiq_curate.index.file_hash()` returns. If not provided,
    we fall back to hashing the text body.
    """
    import json
    import time

    from iiq_curate import index as idx_mod

    settings = idx_mod.load_smart_env_settings()
    min_chars = settings.min_chars

    # Compute content hash
    if content_hash is not None:
        cur_hash = content_hash
    else:
        cur_hash = idx_mod.content_hash(text)
    now_ms = int(time.time() * 1000)
    lines = text.splitlines()
    file_size = len(text)

    out_lines: list[str] = []

    # smart_sources entry (whole-file embedding)
    if source_vec is not None:
        out_lines.append(
            '"smart_sources:' + rel_path + '": ' + json.dumps(
                {
                    "path": rel_path,
                    "last_embed": {"hash": cur_hash, "at": now_ms},
                    "embeddings": {
                        model_key: {"vec": source_vec.tolist(), "hash": cur_hash, "at": now_ms}
                    },
                }
            )
        )
    else:
        out_lines.append(
            '"smart_sources:' + rel_path + '": ' + json.dumps(
                {
                    "path": rel_path,
                    "last_embed": {"hash": cur_hash, "at": now_ms},
                    "embeddings": {},
                }
            )
        )

    # smart_blocks entries
    for heading_path, vec, start_line, end_line in block_vecs:
        section_text = "\n".join(lines[start_line - 1 : end_line])
        size = len(section_text)
        # Build the full block key: rel_path#H1#H2...
        key = rel_path + "#" + "#".join(heading_path)
        # Per Smart Connections convention, a block at depth n also gets a
        # child numbered entry; we'll emit the leaf only for simplicity.
        has_emb = vec is not None and size >= min_chars
        if has_emb:
            inner = {
                "path": None,
                "last_embed": {"hash": cur_hash, "at": now_ms},
                "embeddings": {
                    model_key: {"vec": (vec.tolist() if vec is not None else []), "hash": cur_hash, "at": now_ms}
                },
                "text": None,
                "length": size,
                "last_read": {"hash": cur_hash, "at": now_ms},
                "key": key,
                "lines": [start_line, end_line],
                "size": size,
                "outlinks": [],
                "class_name": "SmartBlock",
            }
        else:
            inner = {
                "path": None,
                "last_embed": {"hash": None, "at": None},
                "embeddings": {},
                "text": None,
                "length": 0,
                "last_read": {"hash": cur_hash, "at": now_ms},
                "key": key,
                "lines": [start_line, end_line],
                "size": size,
                "outlinks": [],
                "class_name": "SmartBlock",
            }
        out_lines.append('"smart_blocks:' + key + '": ' + json.dumps(inner))

    # Join with commas (matching Smart Connections format) and trailing newline
    return ",\n".join(out_lines) + "\n"

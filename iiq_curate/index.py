"""Read the iiq-reference vault: .md files, .xml examples, .ajson embeddings.

The `.ajson` format produced by Smart Connections is JSON-Lines where each line
is a single JSON object keyed by either:
  * `smart_sources:<relative/path.md>`     (whole-file embedding)
  * `smart_blocks:<relative/path.md>#<heading1>[#<headingN>][#{n}]` (block embedding)

Block embeddings are gated by `min_chars` (default 200). Smaller blocks have
`embeddings: {}` and a null `vec`.

This module provides:
  * `Vault` — high-level facade
  * `load_smart_env_settings` — read smart_env.json
  * `load_embedding_model_spec` — read embedding model metadata
  * `iter_ajson` / `load_ajson` — stream or load one .ajson file
  * `iter_markdown` / `read_markdown` — list/read .md files
  * `iter_xml` — list .xml examples
  * `VaultIndex` — in-memory index of all .md + .ajson pairs, used by retrieve / health
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from iiq_curate import config

# --- Smart Connections settings + model spec --------------------------------


def load_smart_env_settings(path: Path | None = None) -> config.SmartEnvSettings:
    if path is None:
        path = config.SMART_ENV_CONFIG
    """Load relevant settings from .smart-env/smart_env.json. Falls back to defaults on error."""
    if not path.exists():
        return config.SmartEnvSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return config.SmartEnvSettings()

    sb = raw.get("smart_blocks", {}) or {}
    ss = raw.get("smart_sources", {}) or {}
    em = (ss.get("embed_model") or {}).get("transformers") or {}
    cl = raw.get("connections_lists", {}) or {}
    model_key = em.get("model_key") or config.DEFAULT_EMBEDDING_MODEL.model_key
    spec = config.EmbeddingModelSpec(
        model_key=model_key,
        dims=config.DEFAULT_EMBEDDING_MODEL.dims,
        max_tokens=config.DEFAULT_EMBEDDING_MODEL.max_tokens,
    )
    return config.SmartEnvSettings(
        min_chars=int(sb.get("min_chars", ss.get("min_chars", 200))),
        embed_blocks=bool(sb.get("embed_blocks", True)),
        excluded_headings=ss.get("excluded_headings", ""),
        file_exclusions=ss.get("file_exclusions", "Untitled"),
        folder_exclusions=ss.get("folder_exclusions", ""),
        embedding_model=spec,
        results_limit=int(cl.get("results_limit", 20)),
        score_algo=cl.get("score_algo_key", "similarity"),
    )


def load_embedding_model_spec(path: Path | None = None) -> config.EmbeddingModelSpec:
    if path is None:
        path = config.EMBEDDING_MODELS_CONFIG
    """Read the first model entry from embedding_models.ajson. Returns default on failure."""
    if not path.exists():
        return config.DEFAULT_EMBEDDING_MODEL
    try:
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            return config.DEFAULT_EMBEDDING_MODEL
        text = re.sub(r",\s*$", "", text)
        obj = json.loads("{" + text + "}")
        for value in obj.values():
            if isinstance(value, dict) and "model_key" in value:
                return config.EmbeddingModelSpec(
                    model_key=str(value.get("model_key", config.DEFAULT_EMBEDDING_MODEL.model_key)),
                    dims=int(value.get("dims", config.DEFAULT_EMBEDDING_MODEL.dims)),
                    max_tokens=int(value.get("max_tokens", config.DEFAULT_EMBEDDING_MODEL.max_tokens)),
                )
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return config.DEFAULT_EMBEDDING_MODEL


# --- Filename ↔ path mapping for .ajson -------------------------------------


def ajson_filename_for(rel_path: str) -> str:
    """`blueprints/XML_Rule.md` → `blueprints_XML_Rule_md.ajson`."""
    return rel_path.replace("/", "_").replace(".", "_") + ".ajson"


def ajson_path_for(rel_path: str) -> Path:
    return config.EMBEDDING_CACHE_DIR / ajson_filename_for(rel_path)


# --- .ajson streaming --------------------------------------------------------


def iter_ajson(path: Path) -> Iterator[dict]:
    """Yield each entry from a Smart Connections .ajson file.

    Despite the `.ajson` extension (suggesting JSON-Lines), the actual format
    produced by Smart Connections is a single concatenated object of the form:

        "smart_sources:<path>": {"path": "...", "embeddings": {...}},
        "smart_blocks:<path>#<heading>": {...},
        ...

    with a trailing comma after each entry but no outer `{...}` wrapper. To
    parse it, we wrap the content in `{}` after stripping the trailing comma
    and parse it as one big JSON object. Each top-level key/value pair is
    then yielded with the key set as the `key` field on the inner value.
    """
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if not text:
        return
    # Strip a trailing comma if present, then wrap in braces
    text = re.sub(r",\s*$", "", text)
    try:
        obj = json.loads("{" + text + "}")
    except json.JSONDecodeError as e:
        yield {"__corrupt__": True, "__error__": str(e)}
        return
    if not isinstance(obj, dict):
        return
    for key, value in obj.items():
        if not isinstance(value, dict):
            continue
        # The top-level key (e.g. "smart_sources:..." or "smart_blocks:...")
        # is authoritative; the inner value's own `key` field (set by Smart
        # Connections to the path-only) is not what we want for filtering.
        value["key"] = key
        yield value


def load_ajson(path: Path) -> list[dict]:
    """Load all entries from a .ajson file into a list."""
    return list(iter_ajson(path))


# --- .md / .xml file listing -------------------------------------------------


def _is_within_vault(path: Path) -> bool:
    try:
        path.resolve().relative_to(config.VAULT_ROOT.resolve())
        return True
    except ValueError:
        return False


def iter_markdown(
    folders: Iterable[str] | None = None,
    vault: Path | None = None,
) -> Iterator[Path]:
    if folders is None:
        folders = config.CONTENT_FOLDERS
    if vault is None:
        vault = config.VAULT_ROOT
    """Yield all .md files under each named folder inside the vault.

    Excludes any file whose path contains one of `config.EXCLUDED_PATH_PARTS`
    (e.g. `_proposals/`, `_curator/`, `.smart-env/`, `.obsidian/`).
    """
    for folder in folders:
        base = vault / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            if not _is_within_vault(path):
                continue
            if any(part in config.EXCLUDED_PATH_PARTS for part in path.parts):
                continue
            yield path


def iter_xml(vault: Path | None = None) -> Iterator[Path]:
    if vault is None:
        vault = config.VAULT_ROOT
    """Yield all .xml files in iiq-reference/examples/.

    Excludes `_proposals/`, `_curator/`, etc.
    """
    base = vault / config.XML_FOLDER
    if not base.is_dir():
        return
    for path in sorted(base.rglob("*.xml")):
        if not _is_within_vault(path):
            continue
        if any(part in config.EXCLUDED_PATH_PARTS for part in path.parts):
            continue
        yield path


def relpath(path: Path, vault: Path | None = None) -> str:
    if vault is None:
        vault = config.VAULT_ROOT
    """Return path relative to vault using forward slashes."""
    return path.resolve().relative_to(vault.resolve()).as_posix()


# --- Markdown parsing --------------------------------------------------------


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_FENCE_RE = re.compile(r"^```", re.MULTILINE)


@dataclass
class MarkdownSection:
    heading: str               # e.g. "Advanced Architectural Rules for AI Generation"
    level: int                 # 1..6
    start_line: int            # 1-based
    end_line: int              # inclusive
    text: str                  # full section text (heading + body)


@dataclass
class MarkdownDoc:
    path: Path
    rel_path: str
    text: str
    lines: list[str]
    title: str                 # first H1 (or filename stem)
    sections: list[MarkdownSection] = field(default_factory=list)
    frontmatter: dict = field(default_factory=dict)

    def block_key(self, section: MarkdownSection) -> str:
        """Reproduce Smart Connections block-key format for a section heading."""
        return self.rel_path


def read_markdown(path: Path, vault: Path | None = None) -> MarkdownDoc:
    if vault is None:
        vault = config.VAULT_ROOT
    """Parse a .md file into a structured MarkdownDoc. Frontmatter is stripped
    out of `text` (if present) and exposed via `frontmatter`."""
    text = path.read_text(encoding="utf-8")
    fm: dict = {}
    body = text
    # Detect YAML frontmatter: starts with `---\n` and contains another `---\n` line
    if text.startswith("---\n") or text.startswith("---\r\n"):
        # Find closing delimiter
        m = re.search(r"^---\s*$", text.split("\n", 1)[1] if text.startswith("\n") else text, re.MULTILINE)
        # Simpler approach: splitlines and walk
        lines = text.splitlines(keepends=True)
        if lines and lines[0].strip() == "---":
            for i in range(1, len(lines)):
                if lines[i].strip() == "---":
                    fm_block = "".join(lines[1:i])
                    try:
                        import yaml  # local import to keep module cheap
                        fm = yaml.safe_load(fm_block) or {}
                        if not isinstance(fm, dict):
                            fm = {}
                    except Exception:
                        fm = {}
                    body = "".join(lines[i + 1 :])
                    break

    lines_list = body.splitlines()
    # Title = first H1
    title = path.stem
    for line in lines_list:
        m = _HEADING_RE.match(line)
        if m and len(m.group(1)) == 1:
            title = m.group(2).strip()
            break

    # Build sections
    sections: list[MarkdownSection] = []
    heading_positions: list[tuple[int, int, str]] = []  # (line_no, level, heading)
    for i, line in enumerate(lines_list, start=1):
        m = _HEADING_RE.match(line)
        if m:
            heading_positions.append((i, len(m.group(1)), m.group(2).strip()))

    for idx, (start_line, level, heading) in enumerate(heading_positions):
        end_line = heading_positions[idx + 1][0] - 1 if idx + 1 < len(heading_positions) else len(lines_list)
        section_text = "\n".join(lines_list[start_line - 1 : end_line])
        sections.append(
            MarkdownSection(
                heading=heading,
                level=level,
                start_line=start_line,
                end_line=end_line,
                text=section_text,
            )
        )

    return MarkdownDoc(
        path=path,
        rel_path=relpath(path, vault),
        text=body,
        lines=lines_list,
        title=title,
        sections=sections,
        frontmatter=fm,
    )


# --- Hashing -----------------------------------------------------------------


def file_hash(path: Path) -> str:
    """Short content hash (6 chars) matching Smart Connections' convention."""
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()[:6]


def content_hash(text: str) -> str:
    """Short content hash (6 chars) matching Smart Connections' convention."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]


# --- In-memory vault index ---------------------------------------------------


@dataclass
class IndexedFile:
    """One .md file plus its current .ajson cache state."""

    doc: MarkdownDoc
    ajson_path: Path
    ajson_entries: list[dict]
    source_embed: dict | None = None     # the smart_sources entry (may be missing)
    block_embeds: list[dict] = field(default_factory=list)
    needs_reindex: bool = False
    cache_age_ms: int | None = None

    @property
    def source_hash(self) -> str | None:
        if not self.source_embed:
            return None
        le = self.source_embed.get("last_embed") or {}
        return le.get("hash")

    @property
    def block_count(self) -> int:
        return len(self.block_embeds)

    @property
    def has_vector(self) -> bool:
        return self.source_embed is not None and bool(
            (self.source_embed.get("embeddings") or {}).get(
                # match any model — caller should pass spec
                "", {}
            )
        )


class VaultIndex:
    """In-memory index of the vault. Built once, queried many times."""

    def __init__(self, settings: config.SmartEnvSettings | None = None) -> None:
        self.settings = settings or load_smart_env_settings()
        self.model = load_embedding_model_spec()
        self.files: dict[str, IndexedFile] = {}
        self._build()

    def _build(self) -> None:
        for md_path in iter_markdown():
            doc = read_markdown(md_path)
            ajson_path = ajson_path_for(doc.rel_path)
            entries = load_ajson(ajson_path) if ajson_path.exists() else []
            source_embed: dict | None = None
            block_embeds: list[dict] = []
            for entry in entries:
                if entry.get("__corrupt__"):
                    continue
                key = entry.get("key", "")
                if key.startswith("smart_sources:"):
                    source_embed = entry
                elif key.startswith("smart_blocks:"):
                    block_embeds.append(entry)

            # Determine cache age in ms
            cache_age_ms: int | None = None
            if source_embed:
                le = source_embed.get("last_embed") or {}
                at = le.get("at")
                if isinstance(at, (int, float)):
                    cache_age_ms = int((datetime.now(tz=timezone.utc).timestamp() * 1000) - at)

            # Does the file need re-indexing?
            current_hash = file_hash(md_path)
            cached_hash = (source_embed or {}).get("last_embed", {}).get("hash") if source_embed else None
            needs_reindex = cached_hash != current_hash

            self.files[doc.rel_path] = IndexedFile(
                doc=doc,
                ajson_path=ajson_path,
                ajson_entries=entries,
                source_embed=source_embed,
                block_embeds=block_embeds,
                needs_reindex=needs_reindex,
                cache_age_ms=cache_age_ms,
            )

    def __len__(self) -> int:
        return len(self.files)

    def __iter__(self) -> Iterator[IndexedFile]:
        return iter(self.files.values())

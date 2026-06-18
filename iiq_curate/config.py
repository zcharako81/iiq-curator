"""Configuration: paths, constants, embedding model metadata.

Vault root discovery (first wins):
  1. Explicit call to `configure(vault_root=...)` — used by CLI `--vault`
  2. $IIQ_CURATOR_VAULT environment variable
  3. `vault_root` in ~/.config/iiq-curator/config.toml
  4. `.iiq-curator-vault` marker file (walks up from CWD, like .git)
  5. Fallback: <package>/../../iiq-reference (project-local for legacy compat)
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

# --- Path resolution ---------------------------------------------------------

# This file: <project>/iiq-curator/iiq_curate/config.py
# Project root: <project>/
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

# Mutable vault paths — reassigned by configure() or resolve_vault_root()
VAULT_ROOT: Path = PROJECT_ROOT / "iiq-reference"
SMART_ENV_DIR: Path = VAULT_ROOT / ".smart-env"
EMBEDDING_CACHE_DIR: Path = SMART_ENV_DIR / "multi"
SMART_ENV_CONFIG: Path = SMART_ENV_DIR / "smart_env.json"
EMBEDDING_MODELS_CONFIG: Path = SMART_ENV_DIR / "embedding_models" / "embedding_models.ajson"

# Content folders inside the vault
CONTENT_FOLDERS: tuple[str, ...] = (
    "api",
    "blueprints",
    "examples",
    "javadocs",
    "learned-patterns",
    "product-docs",
    "snippets",
)
XML_FOLDER: str = "examples"

# Subfolders we should NEVER index (curation outputs)
EXCLUDED_PATH_PARTS: frozenset[str] = frozenset({"_proposals", "_curator", ".smart-env", ".obsidian", "node_modules"})

# Where curation proposals get written (NEVER auto-applied)
PROPOSALS_DIR: Path = VAULT_ROOT / "learned-patterns" / "_proposals"
GENERATED_DIR: Path = VAULT_ROOT / "_curator"


# --- Vault root discovery ----------------------------------------------------


def _find_marker_vault() -> Path | None:
    """Walk up from CWD looking for a `.iiq-curator-vault` marker file.

    The marker can be:
      * An empty file — the vault is assumed to be `<marker-dir>/iiq-reference`
      * A file containing a relative or absolute path to the vault root

    Returns the resolved vault root Path, or None if no marker found.
    """
    cwd = Path.cwd().resolve()
    for ancestor in [cwd] + list(cwd.parents):
        marker = ancestor / ".iiq-curator-vault"
        if marker.is_file():
            contents = marker.read_text(encoding="utf-8").strip()
            if contents:
                # Marker contains a path (relative or absolute)
                candidate = ancestor / contents if not Path(contents).is_absolute() else Path(contents)
            else:
                # Empty marker — default to ./iiq-reference next to marker
                candidate = ancestor / "iiq-reference"
            return candidate.resolve()
    return None


def _find_user_config_vault() -> Path | None:
    """Read vault_root from ~/.config/iiq-curator/config.toml (or .ini)."""
    config_dir = Path.home() / ".config" / "iiq-curator"
    toml_path = config_dir / "config.toml"
    ini_path = config_dir / "config.ini"
    candidate: Path | None = None

    for cfg_path in (toml_path, ini_path):
        if not cfg_path.is_file():
            continue
        try:
            text = cfg_path.read_text(encoding="utf-8")
            # Try TOML-like: vault_root = "..."  (simple key = value)
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("vault_root") and "=" in stripped:
                    raw = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                    if raw:
                        candidate = Path(raw).expanduser().resolve()
                        break
            if candidate:
                break
            # Fallback: parse as .ini with a [DEFAULT] or [iiq-curator] section
            parser = configparser.ConfigParser()
            parser.read(str(cfg_path))
            for section in ("DEFAULT", "iiq-curator"):
                if parser.has_option(section, "vault_root"):
                    raw = parser.get(section, "vault_root")
                    candidate = Path(raw).expanduser().resolve()
                    break
        except Exception:
            continue
        if candidate:
            break
    return candidate


def resolve_vault_root(overrides: list[str | Path] | None = None) -> Path:
    """Resolve the vault root using the discovery chain.

    Args:
        overrides: Optional list of path strings/Paths to try first (e.g. from CLI --vault).

    Returns:
        Resolved absolute Path to the vault root.
    """
    candidates: list[Path | None] = []

    # 0. Explicit overrides (e.g. CLI --vault)
    if overrides:
        candidates.extend(Path(p).expanduser().resolve() for p in overrides)

    # 1. Environment variable
    env_val = os.environ.get("IIQ_CURATOR_VAULT")
    if env_val:
        candidates.append(Path(env_val).expanduser().resolve())

    # 2. User config file
    candidates.append(_find_user_config_vault())

    # 3. Marker file walk
    candidates.append(_find_marker_vault())

    # 4. Fallback (project-relative)
    candidates.append(PROJECT_ROOT / "iiq-reference")

    for c in candidates:
        if c is not None and c.is_dir():
            return c.resolve()

    # Last resort: return the fallback even if it doesn't exist yet
    return (PROJECT_ROOT / "iiq-reference").resolve()


def configure(vault_root: str | Path | None = None) -> Path:
    """Set the vault root and recalculate all dependent paths.

    Call this ONCE at startup (e.g. from cli.py). If `vault_root` is None,
    the discovery chain is run.

    Returns:
        The resolved vault root Path.
    """
    global VAULT_ROOT, SMART_ENV_DIR, EMBEDDING_CACHE_DIR
    global SMART_ENV_CONFIG, EMBEDDING_MODELS_CONFIG
    global PROPOSALS_DIR, GENERATED_DIR

    if vault_root is not None:
        resolved = Path(vault_root).expanduser().resolve()
    else:
        resolved = resolve_vault_root()

    VAULT_ROOT = resolved
    SMART_ENV_DIR = resolved / ".smart-env"
    EMBEDDING_CACHE_DIR = SMART_ENV_DIR / "multi"
    SMART_ENV_CONFIG = SMART_ENV_DIR / "smart_env.json"
    EMBEDDING_MODELS_CONFIG = SMART_ENV_DIR / "embedding_models" / "embedding_models.ajson"
    PROPOSALS_DIR = resolved / "learned-patterns" / "_proposals"
    GENERATED_DIR = resolved / "_curator"

    return resolved


# Auto-configure on import (uses discovery chain, so env var / marker /
# config.toml take effect even without an explicit configure() call).
# But only if VAULT_ROOT hasn't been explicitly overridden yet.
_resolved = resolve_vault_root()
if _resolved != VAULT_ROOT:
    configure(_resolved)


# --- Embedding model ---------------------------------------------------------


@dataclass(frozen=True)
class EmbeddingModelSpec:
    """Metadata for the local embedding model used by Smart Connections."""

    model_key: str  # e.g. "TaylorAI/bge-micro-v2"
    dims: int       # e.g. 384
    max_tokens: int  # e.g. 512
    adapter: str = "transformers"


# Hard-coded fallback when .smart-env/embedding_models/embedding_models.ajson
# is missing. The actual values are loaded from that file at startup.
DEFAULT_EMBEDDING_MODEL = EmbeddingModelSpec(
    model_key="TaylorAI/bge-micro-v2",
    dims=384,
    max_tokens=512,
)


# --- Smart Connections settings (loaded from smart_env.json) -----------------


@dataclass(frozen=True)
class SmartEnvSettings:
    """Read-only snapshot of the relevant Smart Connections settings."""

    min_chars: int = 200           # blocks smaller than this are NOT embedded
    embed_blocks: bool = True
    excluded_headings: str = ""
    file_exclusions: str = "Untitled"
    folder_exclusions: str = ""
    embedding_model: EmbeddingModelSpec = field(default_factory=lambda: DEFAULT_EMBEDDING_MODEL)
    results_limit: int = 20
    score_algo: str = "similarity"


# --- Lint rules (configurable per-project) ------------------------------------

# Standard logger — override per project via your AGENTS.md or config.
# The default is a neutral placeholder; replace with your org's logger.
STANDARD_LOGGER = "com.example.beanshell.Technical"
# Alternative logger (legacy convention)
LEGACY_LOGGER = "rule.custom.logger"
ALLOWED_LOGGERS: frozenset[str] = frozenset({STANDARD_LOGGER, LEGACY_LOGGER})

# Mandatory log message prefix
LOG_PREFIX = "[CUSTOM LOG]"

# Naming convention prefix for new IIQ objects.
# Override this in your project's AGENTS.md or config.
NAMING_PREFIX = "PRJ-"

# Java 1.8 forbidden syntax in BeanShell sources
JAVA_9_FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bvar\s+\w+\s*=", "`var` keyword (Java 10+) — use explicit type"),
    (r"\bList\.of\s*\(", "`List.of(...)` (Java 9+) — use `Arrays.asList(...)` or `new ArrayList<>()`"),
    (r"\bMap\.of\s*\(", "`Map.of(...)` (Java 9+) — use `new HashMap<>()`"),
    (r"\bSet\.of\s*\(", "`Set.of(...)` (Java 9+) — use `new HashSet<>()`"),
    (r"\.\.\.\s*\w+\s*\)", "varargs on records (Java 14+) — use array varargs"),
)


# --- Output formatting -------------------------------------------------------

FRONTMATTER_DELIM = "---"


def ensure_dirs() -> None:
    """Create directories we may write to (idempotent)."""
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)

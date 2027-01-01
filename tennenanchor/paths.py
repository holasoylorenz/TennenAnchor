"""
Package resource and runtime data path resolution for TennenAnchor.

Separates read-only bundled package data (`tennenanchor/knowledge/`) from
writable runtime data (friction ledger, screenshots, recordings, policy weight
overrides) so TennenAnchor works identically from a PyPI wheel install in
read-only `site-packages` and from a local source checkout.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
BUNDLED_KNOWLEDGE_DIR = PACKAGE_ROOT / "knowledge"


def get_bundled_profiles_dir() -> Path:
    """Returns the bundled read-only App-AST profiles directory."""
    return BUNDLED_KNOWLEDGE_DIR / "apps"


def get_bundled_policies_dir() -> Path:
    """Returns the bundled read-only Behavior Tree policies directory."""
    return BUNDLED_KNOWLEDGE_DIR / "policies"


def get_user_data_dir() -> Path:
    """
    Returns the writable runtime data directory for TennenAnchor.

    Priority:
    1. `TENNENANCHOR_DATA_DIR` environment variable if set.
    2. `%LOCALAPPDATA%/TennenAnchor` on Windows (or `~/.tennenanchor` fallback).
    """
    override = os.environ.get("TENNENANCHOR_DATA_DIR")
    if override and override.strip():
        return Path(override.strip()).expanduser()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "TennenAnchor"

    return Path.home() / ".tennenanchor"


def get_default_ledger_path() -> Path:
    """Returns the writable friction ledger JSON path."""
    return get_user_data_dir() / "friction_ledger.json"


def get_default_screenshots_dir() -> Path:
    """Returns the writable Tier 2 screenshot escalation directory."""
    return get_user_data_dir() / "screenshots"


def get_default_recordings_dir() -> Path:
    """Returns the writable session GIF recordings directory."""
    return get_user_data_dir() / "recordings"


def get_default_topology_ledger_path() -> Path:
    """Returns the writable circuit topology metadata ledger path."""
    return get_user_data_dir() / "circuit_topology_metadata.json"

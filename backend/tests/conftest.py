"""Shared pytest configuration and deterministic host-config isolation fixtures."""

from __future__ import annotations

from pathlib import Path
import pytest

import app.mcp.catalog as mcp_catalog


@pytest.fixture(autouse=True)
def isolate_antigravity_global_gemini_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Path:
    """Isolate tests from the host user's real ~/.gemini/config directory by default."""
    empty_dir = tmp_path / "empty-gemini-config"
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: empty_dir)
    return empty_dir

"""Tests for config loading and the starter template."""

from __future__ import annotations

from pathlib import Path

from periscope.config import (
    STARTER_TOML,
    Config,
    load_config,
    write_starter_config,
)


def test_default_config_values():
    cfg = Config()
    assert cfg.provider.name == "claude"
    assert cfg.provider.model.startswith("claude-")
    assert cfg.provider.max_tokens == 4096
    assert cfg.tools.shell_safe_prefixes, "need some safe prefixes by default"
    assert cfg.tools.shell_blocklist, "need some blocklisted substrings"


def test_starter_template_renders_without_braces():
    # STARTER_TOML uses .format() placeholders; writing it shouldn't
    # leave any literal `{home}` in the output.
    rendered = STARTER_TOML.format(home="/x", notes="/y")
    assert "{home}" not in rendered
    assert "{notes}" not in rendered


def test_write_starter_then_load_roundtrip(tmp_path):
    home = tmp_path / "pscope"
    path = write_starter_config(home)
    assert path.exists()
    cfg = load_config(home)
    assert cfg.provider.name == "claude"


def test_load_config_without_file_uses_defaults(tmp_path):
    cfg = load_config(tmp_path / "does-not-exist")
    assert cfg.provider.name == "claude"


def test_write_starter_is_idempotent(tmp_path):
    home = tmp_path / "pscope"
    first = write_starter_config(home)
    original = first.read_text(encoding="utf-8")
    # Second call must not overwrite — the user may have edited the file.
    first.write_text(original + "\n# user edit\n", encoding="utf-8")
    second = write_starter_config(home)
    assert second == first
    assert "# user edit" in second.read_text(encoding="utf-8")

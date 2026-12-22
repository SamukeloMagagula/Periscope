"""Tests for the shell autorun gate.

The gate's whole job is to make sure anything auto-run is harmless in
the literal sense — a single argv, no shell metacharacters, no control
bytes, matching a safe prefix. If any of those checks regress, a
model-crafted command could escape straight to the shell.
"""

from __future__ import annotations

from periscope.config import Config
from periscope.tools import shell


def _cfg(prefixes=None):
    cfg = Config()
    if prefixes is not None:
        cfg.tools.shell_safe_prefixes = list(prefixes)
    return cfg


def test_safe_prefix_autoruns():
    assert shell.is_safe("ls -la /tmp", _cfg())
    assert shell.is_safe("whoami", _cfg())


def test_unknown_command_not_safe():
    assert not shell.is_safe("rm file", _cfg())


def test_metachar_blocks_autorun():
    # Even a command that starts with `ls` cannot autorun if it includes
    # a shell metachar — the shell would interpret it on `shell=True`.
    for meta in [";", "&", "|", ">", "<", "$", "(", ")", "`"]:
        cmd = f"ls -la {meta} rm"
        assert not shell.is_safe(cmd, _cfg()), f"meta {meta!r} slipped past"


def test_newline_blocks_autorun():
    assert not shell.is_safe("ls\nrm -rf /", _cfg())


def test_carriage_return_blocks_autorun():
    assert not shell.is_safe("ls\r\nrm", _cfg())


def test_control_byte_blocks_autorun():
    assert not shell.is_safe("ls\x00rm", _cfg())
    assert not shell.is_safe("ls\x1b[31m", _cfg())


def test_argv_prefix_match_not_substring():
    # `lsof` must not match the `ls` prefix even though it starts with
    # those letters — argv[0] is what we compare on, not the raw string.
    assert not shell.is_safe("lsof", _cfg())


def test_multi_token_prefix_matches():
    assert shell.is_safe("systemctl status nginx", _cfg())
    # `systemctl start` is NOT on the safe list — only `status`/`is-active`
    # /`list-units` are. Must prompt.
    assert not shell.is_safe("systemctl start nginx", _cfg())


def test_env_scrub_drops_api_keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("OTHER_API_KEY", "nope")
    monkeypatch.setenv("SAFE_VAR", "ok")
    env = shell._scrub_env()
    assert "ANTHROPIC_API_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert "OTHER_API_KEY" not in env
    assert env.get("SAFE_VAR") == "ok"


def test_empty_command_rejected():
    out = shell._run({"command": ""}, _cfg(), lambda prompt: True)
    assert out.startswith("ERROR")


def test_blocklisted_command_refused():
    out = shell._run(
        {"command": "rm -rf / --no-preserve-root"},
        _cfg(),
        lambda prompt: True,
    )
    assert "REFUSED" in out


def test_confirmer_declines_blocks_run():
    # `touch` isn't on the safe list so the gate must call the
    # confirmer; a decline must prevent execution.
    out = shell._run(
        {"command": "touch /tmp/periscope-test-should-not-exist"},
        _cfg(),
        lambda prompt: False,
    )
    assert "REFUSED by user" in out

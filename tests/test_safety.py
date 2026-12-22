"""Tests for the data-protection layer.

These cover the three things safety.py is responsible for: what paths
we refuse to touch, what content we scrub, and what the audit log
records. If any of these regress, the agent will start leaking.
"""

from __future__ import annotations

import json
from pathlib import Path

from periscope import safety


# --- path blocklist --------------------------------------------------------


def test_ssh_dir_is_secret():
    assert safety.is_secret_path(Path.home() / ".ssh" / "id_rsa")


def test_env_file_is_secret():
    assert safety.is_secret_path(Path("/srv/app/.env"))
    assert safety.is_secret_path(Path("/srv/app/.env.production"))


def test_pem_file_is_secret():
    assert safety.is_secret_path(Path("/tmp/server.pem"))
    assert safety.is_secret_path(Path("/tmp/CLIENT.KEY"))  # case-insensitive


def test_shell_history_is_secret():
    assert safety.is_secret_path(Path.home() / ".bash_history")
    assert safety.is_secret_path(Path.home() / ".psql_history")


def test_periscope_home_is_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("PERISCOPE_HOME", str(tmp_path / "periscope"))
    # Even without the dir existing, the path resolution should still
    # match the home prefix.
    target = tmp_path / "periscope" / "audit.jsonl"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    assert safety.is_secret_path(target)


def test_regular_file_is_not_secret(tmp_path):
    f = tmp_path / "notes.md"
    f.write_text("hello")
    assert not safety.is_secret_path(f)


# --- content redaction -----------------------------------------------------


def test_redact_aws_key():
    out, kinds = safety.redact("key = AKIAIOSFODNN7EXAMPLE and some text")
    assert "AKIA" not in out
    assert "aws-access-key" in kinds


def test_redact_github_token():
    out, kinds = safety.redact("token=ghp_" + "x" * 36)
    assert "ghp_" not in out
    assert "github-token" in kinds


def test_redact_anthropic_key():
    out, kinds = safety.redact("ANTHROPIC_API_KEY=sk-ant-" + "a" * 40)
    assert "sk-ant-aaaa" not in out
    # Either the explicit anthropic-key pattern or the api-key-assignment
    # catch-all should fire — both count as redacted.
    assert kinds


def test_redact_pem_block():
    pem = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "AAAAB3NzaC1yc2EAAAADAQABAAABAQ...\n"
        "-----END RSA PRIVATE KEY-----"
    )
    out, kinds = safety.redact(pem)
    assert "BEGIN RSA PRIVATE KEY" not in out or "REDACTED" in out
    assert "pem-private-key" in kinds


def test_redact_truncated_pem_block():
    # A dumped file chopped mid-key must still redact.
    pem = "-----BEGIN PRIVATE KEY-----\nABCDEFGHIJKLMNOPQRSTUVWX"
    out, kinds = safety.redact(pem)
    assert "pem-private-key" in kinds
    assert "ABCDEFGH" not in out


def test_redact_leaves_clean_text_alone():
    text = "the quick brown fox jumps over 42 lazy dogs"
    out, kinds = safety.redact(text)
    assert out == text
    assert kinds == []


def test_redact_any_recurses():
    payload = {
        "cmd": "echo",
        "args": ["--key", "ghp_" + "y" * 36],
        "env": {"GITHUB_TOKEN": "ghp_" + "z" * 36},
    }
    scrubbed = safety.redact_any(payload)
    flat = json.dumps(scrubbed)
    assert "ghp_y" not in flat
    assert "ghp_z" not in flat


# --- audit log -------------------------------------------------------------


def test_audit_writes_jsonl_and_redacts(tmp_path):
    home = tmp_path / "pscope"
    safety.audit(
        home,
        "tool_call",
        tool="shell",
        args={"command": "echo AKIAIOSFODNN7EXAMPLE"},
        result_preview="sk-ant-" + "q" * 40,
        result_bytes=50,
    )
    log = (home / "audit.jsonl").read_text(encoding="utf-8").strip()
    row = json.loads(log)
    assert row["event"] == "tool_call"
    assert row["tool"] == "shell"
    # Args + result_preview both passed through redact.
    assert "AKIA" not in log
    assert "sk-ant-qqqq" not in log

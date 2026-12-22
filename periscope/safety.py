"""Data-protection guardrails used by every tool.

Three concerns live here, so the tool modules don't each reinvent them:

1. **Secret path blocklist.** Some paths are never OK to hand to the
   model by default: SSH/GPG keys, AWS/GCP/kube/Docker auth files,
   browser profiles, shell history, systemd credentials. `is_secret_path`
   returns True for any of them, regardless of `file_roots`. The
   `read_file` tool refuses these outright; `list_files` elides them
   from the listing.

2. **Secret content redaction.** Even when a file is on the allow
   path (or a command's stdout is innocuous-looking), it may still
   contain secrets — a stray PEM block, an AWS access key, a GitHub
   token. `redact` scrubs those patterns to `<REDACTED:kind>` and
   reports which kinds it found so the model knows to stop and ask.

3. **Audit log.** Every tool call and its (redacted) result is
   appended to `audit.jsonl` under `$PERISCOPE_HOME`, 0600. The file
   is append-only from the tool's view; a user who wants to rotate
   it can `mv` it and the next call starts fresh.

Nothing here reaches the network or executes any tool code.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Tuple


# --- secret path blocklist --------------------------------------------------

# Patterns are glob-style, matched against the fully resolved absolute
# path. `~` is expanded by the caller before matching.
#
# Rule of thumb for what belongs here: if seeing this file's bytes
# would hand a casual attacker ongoing access to anything (an account,
# a server, a signing key, a session cookie), block it by default.
_SECRET_PATH_GLOBS: List[str] = [
    # SSH
    "*/.ssh/id_*",
    "*/.ssh/*_rsa",
    "*/.ssh/*_ed25519",
    "*/.ssh/*_ecdsa",
    "*/.ssh/*_dsa",
    "*/.ssh/known_hosts",
    "*/.ssh/authorized_keys",
    # GPG
    "*/.gnupg/*.gpg",
    "*/.gnupg/private-keys-v1.d/*",
    "*/.gnupg/pubring.kbx",
    "*/.gnupg/*.conf",
    # Cloud / container creds
    "*/.aws/credentials",
    "*/.aws/config",
    "*/.gcloud/*",
    "*/.config/gcloud/*",
    "*/.kube/config",
    "*/.docker/config.json",
    "*/.docker/certs/*",
    # Dev-tool auth
    "*/.config/gh/hosts.yml",
    "*/.config/git/credentials",
    "*/.git-credentials",
    "*/.netrc",
    "*/.pgpass",
    "*/.my.cnf",
    "*/.npmrc",
    "*/.pypirc",
    "*/.yarnrc",
    # Browser profiles (session cookies, saved passwords live here)
    "*/.mozilla/firefox/*",
    "*/.config/google-chrome/*",
    "*/.config/chromium/*",
    "*/Library/Application Support/Google/Chrome/*",
    # Shell history (often carries one-off secrets the user pasted)
    "*/.bash_history",
    "*/.zsh_history",
    "*/.psql_history",
    "*/.mysql_history",
    "*/.lesshst",
    # Generic .env / secrets
    "*/.env",
    "*/.env.*",
    # Key / cert files anywhere
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    # Periscope's own secrets / audit
    "*/.config/periscope/audit.jsonl",
]


def is_secret_path(path: Path) -> bool:
    """True if `path` matches a built-in secret-file pattern."""
    resolved = str(path.expanduser())
    # Normalise separator so Windows users aren't a special case.
    probe = resolved.replace("\\", "/")
    name = Path(resolved).name
    for pattern in _SECRET_PATH_GLOBS:
        # fnmatch handles the globs; the trailing-name check catches
        # patterns like "*.pem" where we only care about the extension.
        if fnmatch.fnmatch(probe, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


# --- content redaction ------------------------------------------------------

# Each entry: (kind label, compiled regex). The regex captures one
# occurrence; `redact` substitutes it with `<REDACTED:kind>`.
#
# These patterns err on the side of visible false positives (a tool
# output saying "<REDACTED: ...> looked suspicious to Periscope") rather
# than missing a real secret. The user can always rerun with the exact
# command they want, through the confirmer, if a legitimate match was
# scrubbed.
_SECRET_CONTENT_PATTERNS: List[Tuple[str, re.Pattern]] = [
    (
        "pem-private-key",
        re.compile(
            r"-----BEGIN (?:RSA |DSA |EC |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY-----"
            r"[\s\S]+?"
            r"-----END (?:RSA |DSA |EC |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY-----"
        ),
    ),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws-secret-key", re.compile(r"(?i)aws_secret_access_key\s*=\s*[A-Za-z0-9/+=]{40}")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack-token", re.compile(r"\bxox[abprsot]-[A-Za-z0-9-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe-key", re.compile(r"\bsk_live_[0-9A-Za-z]{20,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}\b")),
    # Generic "KEY = ...long base64/hex..." assignments. Narrow enough
    # not to trip on ordinary config but wide enough for Anthropic,
    # OpenAI, HF, etc.
    (
        "api-key-assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\s*[:=]\s*['\"]?"
            r"[A-Za-z0-9+/=_\-]{24,}['\"]?"
        ),
    ),
]


def redact(text: str) -> Tuple[str, List[str]]:
    """Scrub known secret patterns. Returns (clean_text, kinds_found)."""
    kinds: List[str] = []
    out = text
    for kind, pat in _SECRET_CONTENT_PATTERNS:
        if pat.search(out):
            out = pat.sub(f"<REDACTED:{kind}>", out)
            kinds.append(kind)
    return out, kinds


# --- audit log --------------------------------------------------------------


def _audit_path(home: Path) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    _tighten(home, 0o700)
    return home / "audit.jsonl"


def _tighten(path: Path, mode: int) -> None:
    """Best-effort chmod; no-op on Windows."""
    if os.name == "nt":
        return
    try:
        current = stat.S_IMODE(path.stat().st_mode)
        if current != mode:
            os.chmod(path, mode)
    except OSError:
        pass


def audit(
    home: Path,
    event: str,
    tool: str = "",
    args: Any = None,
    result_preview: str = "",
    result_bytes: int = 0,
    redactions: List[str] | None = None,
    extra: Dict[str, Any] | None = None,
) -> None:
    """Append one audit line. All callers in `tools/` go through this.

    `result_preview` is a short excerpt (≤512 chars) only — the full
    output is never written to the audit file, because the audit file
    itself must not become a secondary leak channel.
    """
    path = _audit_path(home)
    exists = path.exists()
    row: Dict[str, Any] = {
        "ts": _dt.datetime.now().isoformat(timespec="seconds"),
        "event": event,
    }
    if tool:
        row["tool"] = tool
    if args is not None:
        row["args"] = _summarise_args(args)
    if result_preview:
        row["result_preview"] = result_preview[:512]
    if result_bytes:
        row["result_bytes"] = result_bytes
    if redactions:
        row["redactions"] = redactions
    if extra:
        row["extra"] = extra
    try:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except OSError:
        # Better to miss an audit line than to crash the agent on it.
        return
    if not exists:
        _tighten(path, 0o600)


def _summarise_args(args: Any) -> Any:
    """Strip anything bulky from tool args before logging. We don't need
    the full `content` of a `write_file` call in the audit line; the
    model and the user already saw it. Keep the shape and the size."""
    if isinstance(args, dict):
        out: Dict[str, Any] = {}
        for k, v in args.items():
            if isinstance(v, str) and len(v) > 200:
                out[k] = f"<string:{len(v)} bytes>"
            else:
                out[k] = v
        return out
    return args

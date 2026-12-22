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
    # Whole credential/history dirs — anything underneath is sensitive.
    "*/.ssh/*",
    "*/.aws/*",
    "*/.azure/*",
    "*/.gnupg/*",
    "*/.docker/*",
    "*/.kube/*",
    "*/.gcloud/*",
    "*/.config/gcloud/*",
    "*/.config/gh/*",
    "*/.config/git/credentials*",
    # Dev-tool auth files
    "*/.git-credentials",
    "*/.netrc",
    "*/.pgpass",
    "*/.my.cnf",
    "*/.npmrc",
    "*/.pypirc",
    "*/.yarnrc",
    # Browser profiles (POSIX + macOS + Windows AppData)
    "*/.mozilla/firefox/*",
    "*/.config/google-chrome/*",
    "*/.config/chromium/*",
    "*/Library/Application Support/Google/Chrome/*",
    "*/Library/Application Support/Firefox/*",
    "*/AppData/Local/Google/Chrome/*",
    "*/AppData/Roaming/Mozilla/Firefox/*",
    "*/AppData/Local/Microsoft/Edge/*",
    # Shell + REPL history (often carries one-off secrets the user pasted)
    "*/.bash_history",
    "*/.zsh_history",
    "*/.fish_history",
    "*/.local/share/fish/fish_history",
    "*/.local/share/fish/*",
    "*/.psql_history",
    "*/.mysql_history",
    "*/.python_history",
    "*/.node_repl_history",
    "*/.lesshst",
    # PowerShell history (Windows + POSIX)
    "*/AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/*",
    "*/.local/share/powershell/PSReadLine/*",
    # Periscope's own state — static fallback alongside the dynamic
    # PERISCOPE_HOME check below, so a mis-set env var cannot make
    # the audit log readable through the file tools.
    "*/.config/periscope/*",
    # Generic .env / secrets
    "*/.env",
    "*/.env.*",
    # Key / cert files anywhere
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.asc",
]


def _periscope_home_paths() -> set:
    """The resolved path of the Periscope home dir, for blocklist checks.

    Wrapped so `is_secret_path` honours `PERISCOPE_HOME` and the
    default location at the same time — a user who sets the env var
    still gets their `audit.jsonl` and `config.toml` protected.
    """
    from .config import default_home  # lazy to avoid import cycle

    out = set()
    candidates = [default_home(), Path.home() / ".config" / "periscope"]
    for home in candidates:
        try:
            resolved = home.expanduser().resolve()
        except OSError:
            resolved = home.expanduser()
        out.add(str(resolved).replace("\\", "/").casefold())
    return out


def is_secret_path(path: Path) -> bool:
    """True if `path` matches a built-in secret-file pattern.

    Comparison is case-insensitive so `/.SSH/ID_rsa` on a
    case-insensitive FS (macOS default, Windows) is caught the same
    as `/.ssh/id_rsa` on Linux.
    """
    try:
        resolved = str(path.expanduser().resolve())
    except OSError:
        resolved = str(path.expanduser())
    # Normalise separator so Windows users aren't a special case.
    probe = resolved.replace("\\", "/").casefold()
    name = probe.rsplit("/", 1)[-1]
    # Dynamic: any path under the Periscope home is sensitive (config,
    # audit log, reminders). Checked before the static globs so
    # PERISCOPE_HOME takes effect too.
    for home_prefix in _periscope_home_paths():
        if probe == home_prefix or probe.startswith(home_prefix + "/"):
            return True
    for pattern in _SECRET_PATH_GLOBS:
        p = pattern.casefold()
        if fnmatch.fnmatchcase(probe, p) or fnmatch.fnmatchcase(name, p):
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
    # PEM blocks — match terminated OR unterminated (truncated reads
    # could otherwise bypass detection by dropping the END marker).
    (
        "pem-private-key",
        re.compile(
            r"-----BEGIN (?:RSA |DSA |EC |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY-----"
            r"[\s\S]+?"
            r"(?:-----END (?:RSA |DSA |EC |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY-----|\Z)"
        ),
    ),
    # Provider-specific keys — easy to spot, high confidence.
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws-secret-key", re.compile(r"(?i)aws_secret_access_key\s*=\s*[A-Za-z0-9/+=]{40}")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack-token", re.compile(r"\bxox[abprsot]-[A-Za-z0-9-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe-key", re.compile(r"\bsk_live_[0-9A-Za-z]{20,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}\b")),
    # OpenAI / Anthropic / HuggingFace style prefixes.
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    # Generic "KEY = ...long base64/hex..." assignments. The leading
    # `\b` of a previous iteration dropped `ANTHROPIC_API_KEY=`
    # because the word boundary between `_` and `A` doesn't fire —
    # swap to a non-word-char lookbehind and allow identifier
    # prefixes/suffixes around the keyword stem.
    (
        "api-key-assignment",
        re.compile(
            # Anchor directly on the keyword so an identifier like
            # `MY_ANTHROPIC_API_KEY=` still matches — the prefix doesn't
            # carry the secret, only the value on the right-hand side does.
            # Identifier-suffix is bounded to keep the regex linear-time
            # (the only unbounded quantifier is the final value class,
            # which has no backtracking exposure since it's followed
            # only by an optional quote).
            r"(?i)(?:api[_-]?key|secret|token|password|passwd)"
            r"[A-Za-z0-9_\-]{0,64}['\"]?\s*[:=]\s*['\"]?"
            r"[A-Za-z0-9+/=._\-]{16,}['\"]?"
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


def redact_any(value: Any) -> Any:
    """Recursively redact every string inside `value` (list/dict/str).

    Non-string leaves are returned unchanged. Used by `audit` so the
    log never records a secret even if a tool-call argument or result
    preview happens to contain one.
    """
    if isinstance(value, str):
        return redact(value)[0]
    if isinstance(value, list):
        return [redact_any(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_any(v) for k, v in value.items()}
    return value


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
        row["args"] = redact_any(_summarise_args(args))
    if result_preview:
        # Redact BEFORE truncating — otherwise a half-captured secret
        # at byte 510 slips through as "sk-ant-xxxxx..." with the end
        # chopped off.
        row["result_preview"] = redact(result_preview)[0][:512]
    if result_bytes:
        row["result_bytes"] = result_bytes
    if redactions:
        row["redactions"] = redactions
    if extra:
        row["extra"] = redact_any(extra)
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

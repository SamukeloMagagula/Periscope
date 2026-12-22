"""Load the assistant's config from disk.

Config lives at `~/.config/periscope/config.toml` by default. Env var
`PERISCOPE_HOME` overrides the base directory. First run writes a
starter config with the provider set to Claude and the tool roots
pointed at sensible defaults.

Nothing here reaches the network or runs tool code — this module just
reads/writes TOML. Secrets stay out of the file: the Claude API key
comes from `ANTHROPIC_API_KEY` in the environment, never from here.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]


DEFAULT_SYSTEM_PROMPT = (
    "You are Periscope, a personal assistant running on the user's own "
    "laptop or Linux server. Be concise. Prefer doing things with the "
    "tools available to you over asking. When you plan destructive or "
    "far-reaching actions, describe them first and wait for confirmation. "
    "You have access to the user's shell, filesystem roots they have "
    "allow-listed, a notes directory, and a scheduler for reminders."
)


@dataclass
class ProviderConfig:
    name: str = "claude"  # "claude" or "ollama"
    model: str = "claude-sonnet-5-5"
    # Ollama-only: the HTTP endpoint the Ollama daemon listens on.
    ollama_url: str = "http://127.0.0.1:11434"
    # Max tokens per assistant turn. Claude caps vary by model; 4096
    # is a safe floor across them and plenty for a chat turn.
    max_tokens: int = 4096


@dataclass
class ToolsConfig:
    # Directories the file tool is allowed to read/write under. Any
    # path outside these roots is refused before it reaches the disk.
    file_roots: List[str] = field(default_factory=lambda: [str(Path.home())])
    # Markdown notes directory. Created on first use.
    notes_dir: str = str(Path.home() / "periscope-notes")
    # Shell: commands matching any of these prefixes auto-run without
    # a confirm prompt. Everything else prompts the user.
    #
    # The default list is deliberately narrow: each command has a small
    # flag surface and no option that reads arbitrary files or runs
    # externals. Widen in your own config.toml if you want more.
    #
    # Deliberately NOT on this list (go through read_file / confirmer):
    #   - cat/head/tail/less — bypass the file_roots sandbox on reads.
    #   - env/printenv       — would leak secrets (env is also scrubbed
    #                          before shell exec).
    #   - find               — -exec/-delete turn find into a runner.
    #   - grep / wc / file   — -r / --files0-from read outside the
    #                          sandbox and can echo contents in errors.
    #   - ps                 — -o cmd / -f exposes other users' args.
    #   - git log / branch / diff — --ext-diff, --output, --textconv
    #                          run or write externals.
    #   - which / type       — reveal PATH and shell builtins;
    #                          low-risk but low-value for an agent.
    #   - journalctl         — --vacuum-*, --rotate, --flush,
    #                          --cursor-file mutate journal state.
    shell_safe_prefixes: List[str] = field(
        default_factory=lambda: [
            "ls", "pwd", "whoami", "id", "uname", "uptime",
            "stat",
            "free", "df", "du",
            "systemctl status", "systemctl is-active", "systemctl list-units",
            "git status",
            "docker ps", "docker images",
        ]
    )
    # Commands that are always refused, even with user confirmation —
    # use the CLI directly if you really mean it.
    shell_blocklist: List[str] = field(
        default_factory=lambda: ["rm -rf /", "mkfs", "dd if=", ":(){ :|:& };:"]
    )
    # Enable the Windows desktop tool (mouse/keyboard/screen capture).
    # Default off; only takes effect on Windows regardless.
    enable_windows_desktop: bool = False


@dataclass
class Config:
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT


def default_home() -> Path:
    override = os.environ.get("PERISCOPE_HOME", "").strip()
    return Path(override) if override else Path.home() / ".config" / "periscope"


def config_path(home: Optional[Path] = None) -> Path:
    return (home or default_home()) / "config.toml"


def _load_toml(path: Path) -> Dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_config(home: Optional[Path] = None) -> Config:
    path = config_path(home)
    if not path.exists():
        return Config()
    data = _load_toml(path)
    provider_raw = data.get("provider", {}) or {}
    tools_raw = data.get("tools", {}) or {}
    return Config(
        provider=ProviderConfig(
            name=str(provider_raw.get("name", "claude")),
            model=str(provider_raw.get("model", "claude-sonnet-5-5")),
            ollama_url=str(provider_raw.get("ollama_url", "http://127.0.0.1:11434")),
            max_tokens=int(provider_raw.get("max_tokens", 4096)),
        ),
        tools=ToolsConfig(
            file_roots=list(tools_raw.get("file_roots", [str(Path.home())])),
            notes_dir=str(tools_raw.get("notes_dir", str(Path.home() / "periscope-notes"))),
            shell_safe_prefixes=list(tools_raw.get("shell_safe_prefixes", ToolsConfig().shell_safe_prefixes)),
            shell_blocklist=list(tools_raw.get("shell_blocklist", ToolsConfig().shell_blocklist)),
            enable_windows_desktop=bool(tools_raw.get("enable_windows_desktop", False)),
        ),
        system_prompt=str(data.get("system_prompt", DEFAULT_SYSTEM_PROMPT)),
    )


STARTER_TOML = """# Periscope config.
# Secrets (ANTHROPIC_API_KEY) live in your shell environment, not here.

[provider]
# "claude" (needs ANTHROPIC_API_KEY) or "ollama"
name = "claude"
model = "claude-sonnet-5-5"
# ollama_url = "http://127.0.0.1:11434"
# max_tokens = 4096

[tools]
# File-tool sandbox: paths outside these roots are refused.
file_roots = ["{home}"]
notes_dir = "{notes}"
enable_windows_desktop = false

# Any command starting with one of these prefixes auto-runs. Everything
# else prompts you to confirm before the shell tool touches your box.
# shell_safe_prefixes = [...]  # defaults cover ls/cat/ps/git/systemctl status/...
# shell_blocklist = [...]
"""


def write_starter_config(home: Optional[Path] = None) -> Path:
    base = home or default_home()
    base.mkdir(parents=True, exist_ok=True)
    path = config_path(base)
    if path.exists():
        return path
    body = STARTER_TOML.format(
        home=str(Path.home()).replace("\\", "/"),
        notes=str(Path.home() / "periscope-notes").replace("\\", "/"),
    )
    path.write_text(body, encoding="utf-8")
    return path

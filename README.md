# Periscope

A personal AI assistant that lives on your laptop or Linux server.

Periscope is a long-running CLI agent, not a chatbot wrapper. You
talk to it over SSH or at a local terminal, and it reasons across a
small, deliberate set of tools: the shell on the box it's hosted on,
a sandboxed filesystem, a Markdown notes directory, a reminder
scheduler, and (optionally, on Windows) the mouse/keyboard/screen.

The "brain" is pluggable: run it against the Claude API when you want
the best reasoning, or point it at a local Ollama install when you
want zero network and zero per-call cost. One `provider.name` in the
config file is the whole switch.

## Install

Periscope needs Python 3.10+.

```sh
pip install -e .
```

Or, if you prefer not to install:

```sh
python -m periscope <subcommand>
```

The Windows desktop tools (optional) need `pywin32` and `Pillow`:

```sh
pip install -e ".[windows-desktop]"
```

## First run

```sh
periscope init
```

That writes `~/.config/periscope/config.toml` and creates an empty
notes directory and reminders file.

Set your Claude API key in the environment (secrets don't live in the
config file):

```sh
export ANTHROPIC_API_KEY=sk-ant-...
```

Then:

```sh
periscope chat
```

To swap to Ollama instead:

```toml
# ~/.config/periscope/config.toml
[provider]
name = "ollama"
model = "llama3.1"
# ollama_url = "http://127.0.0.1:11434"
```

Reminders need the background runner — start it under `systemd --user`,
a `tmux` window, or a `nohup`:

```sh
periscope schedule-runner
```

## What it can do

The tools the assistant has access to:

| Tool                 | What it does                                                         |
|----------------------|----------------------------------------------------------------------|
| `shell`              | Run a shell command. Read-only inspection auto-runs; anything else asks you first. Bounded output. |
| `read_file` / `write_file` / `list_files` | Filesystem, sandboxed to `tools.file_roots`. Writes prompt before touching disk. |
| `read_note` / `write_note` / `list_notes` | Markdown notes under `tools.notes_dir`. `append: true` adds a timestamped section. |
| `add_reminder` / `list_reminders` / `remove_reminder` | Schedules reminders; the runner fires them. Accepts `in 10 minutes`, `tomorrow 09:00`, `18:00`, or ISO-8601. |
| `screenshot`, `mouse_move`, `mouse_click` | Windows-only, off by default. Set `enable_windows_desktop = true`. |

Shell safety is a two-list model, both configurable:

- **safe_prefixes** — anything starting with one of these auto-runs
  (defaults cover `ls`, `cat`, `ps`, `df`, `git status`, `systemctl
  status`, `journalctl`, `docker ps/logs` and a dozen more).
- **blocklist** — substring match; refused outright, even with your
  approval. Defaults block the usual foot-guns.

Anything that is neither safe nor blocked prompts you at the terminal
before the subprocess starts.

## Where things live

Under `~/.config/periscope/` (override with `PERISCOPE_HOME`):

- `config.toml` — provider, tool roots, shell safety lists.
- `reminders.json` — scheduled reminders.
- `reminders.log` — append-only record of fired reminders.

Under `~/periscope-notes/` by default:

- `*.md` — one note per file. You can edit these by hand; the tool
  won't lose your changes.

## Why not MCP?

An earlier version of Periscope was an MCP server that let an
external AI (Claude Desktop, Copilot) drive a Windows machine. That
inverted the ownership — the AI was in the driving seat, Periscope
was a dumb capability layer. This rewrite flips it: Periscope *is*
the assistant, and the model it uses is an implementation detail you
can swap.

If you want the MCP-server behaviour back, the git history still has
it.

## Running on a Linux server

```sh
# clone, install
git clone git@github.com:SamukeloMagagula/Periscope.git
cd Periscope
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

# configure
periscope init
$EDITOR ~/.config/periscope/config.toml   # set provider, file roots
export ANTHROPIC_API_KEY=sk-ant-...

# daemonise the reminder runner (user-level systemd unit)
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/periscope-reminders.service <<'EOF'
[Unit]
Description=Periscope reminder runner

[Service]
ExecStart=%h/.local/bin/periscope schedule-runner
Restart=on-failure

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now periscope-reminders.service

# chat
periscope chat
```

SSH in from your laptop whenever you want to talk to it.

## License

See `LICENSE`.

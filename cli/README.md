# kaleem 🐘

Kaleem is the command-line assistant for the homelab server, built with [Typer](https://typer.tiangolo.com/).

It is named after Kaleem, the kumki elephant of the Tamil Nadu forest department, in honour of his many successful kumki operations.

```text
kaleem intro                      # banner + list of all commands
kaleem fuel                       # today's petrol price in Chennai
kaleem fuel -p 7                  # ...plus the previous 7 days (max 9) in a table
kaleem fuel Bengaluru -t diesel   # another city / fuel type
kaleem health                     # battery %, battery wear, CPU temp, load, RAM, disk, uptime
kaleem health -q                  # just the battery %  (same as cat /sys/class/power_supply/BAT0/capacity)
kaleem cpu                        # CPU in use vs free, per-core bars, top 10 processes
kaleem cpu -g -n 5                # ...group processes by name (all chrome together), top 5
kaleem cpu -w                     # live refresh like top (Ctrl+C to stop)
kaleem gpu                        # GPU busy %, VRAM used/free, temp/power, processes on the GPU
                                  # ...plus Docker containers started with --gpus
                                  # (WSL2: per-process usage is hidden by the Windows driver)
sudo $(which kaleem) gpu          # AMD/Intel: also see other users' processes
kaleem --help / kaleem <cmd> -h
```

Defaults can be set per machine with env vars: `KALEEM_CITY=Bengaluru`, `KALEEM_FUEL=diesel`.

## Install on the server

Python 3.9+ is required. Install it as an editable tool, so a `git pull` updates the CLI with no reinstall:

```bash
git clone <this repo> ~/homelab
# pick one:
pipx install -e ~/homelab/cli                    # sudo apt install pipx
uv tool install -e ~/homelab/cli                 # if you use uv

kaleem --install-completion                      # tab completion (bash/zsh/fish)
```

After an update, run `cd ~/homelab && git pull` and you're done. Reinstall only when `pyproject.toml` dependencies change.

For development, run without installing: `cd cli && pip install -e . && kaleem ...` (inside a venv), or `python -m kaleem ...`.

## Layout

```text
cli/
├── pyproject.toml          # deps + the `kaleem` entry point
└── src/kaleem/
    ├── main.py             # root Typer app + command registry  ← register new commands here
    ├── console.py          # shared rich console + fail() helper
    ├── fmt.py              # shared colours, byte sizes, usage bars
    ├── commands/           # CLI layer: args, options, tables, colours
    │   ├── intro.py
    │   ├── cpu.py
    │   ├── fuel.py
    │   ├── gpu.py
    │   └── health.py
    └── services/           # pure logic: API calls, /sys & /proc readers (no printing)
        ├── cpu.py          # /proc/stat + /proc/<pid>/stat sampling
        ├── fuel.py
        ├── gpu.py          # nvidia-smi, or /sys/class/drm + DRM fdinfo (AMD/Intel)
        └── system.py
```

Keep `services/` free of printing and Typer. That way the same code can later be reused by a cron job, a Telegram bot or a dashboard.

## Adding a new utility

**Single command** (`kaleem speedtest`):

```python
# src/kaleem/commands/speedtest.py
import typer
from typing_extensions import Annotated
from kaleem.console import console

def speedtest(server: Annotated[str, typer.Option("--server", "-s")] = "auto") -> None:
    """Run an internet speed test."""
    console.print(f"Testing via {server}…")
```

```python
# src/kaleem/main.py
from kaleem.commands import speedtest
app.command("speedtest")(speedtest.speedtest)
```

**Command group** (`kaleem docker ps`, `kaleem docker restart <name>`):

```python
# src/kaleem/commands/docker.py
import typer
app = typer.Typer(help="Manage containers.", no_args_is_help=True)

@app.command()
def ps(): ...

@app.command()
def restart(name: str): ...
```

```python
# src/kaleem/main.py
from kaleem.commands import docker
app.add_typer(docker.app, name="docker")
```

New commands show up automatically in `kaleem intro` and `kaleem --help`.

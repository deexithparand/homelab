"""`kaleem intro`: who am I and what can I do."""
import platform

import typer
from rich.panel import Panel
from rich.table import Table

from kaleem import __version__
from kaleem.console import console
from kaleem.services import system

ELEPHANT = r"""
             _.--~~~~~~~--._
         _.-'  .--.         `-._
       .'     /    \            `.
      /   o  |      |             \
     |  ,    |      |              |~
     |  |\    \    /               |
      \ | \    `--'      ____     /
       \|  |   |  |     |    |   |
        `--'   |__|     |____|___|
"""

BANNER = r"""
 _         _
| | ____ _| | ___  ___ _ __ ___
| |/ / _` | |/ _ \/ _ \ '_ ` _ \
|   < (_| | |  __/  __/ | | | | |
|_|\_\__,_|_|\___|\___|_| |_| |_|
"""


def intro(ctx: typer.Context) -> None:
    """Say hello and list everything Kaleem can do."""
    console.print(f"[grey70]{ELEPHANT}[/]", end="")
    console.print(f"[bold cyan]{BANNER}[/]")
    console.print(
        Panel.fit(
            f"🐘 Hi, I'm [bold]Kaleem[/], your homelab assistant. [dim]v{__version__}[/]\n"
            f"Running on [bold]{system.hostname()}[/] · {platform.system()} {platform.release()} · "
            f"Python {platform.python_version()}",
            border_style="cyan",
        )
    )
    console.print(
        "[italic dim]Named after Kaleem, the kumki elephant of Tamil Nadu's forest department,\n"
        "honoured for his many successful kumki operations. 🐘[/]"
    )

    # Read the registered commands from the root app, so this list never goes stale.
    root = ctx.find_root().command
    table = Table(show_header=False, box=None, padding=(0, 2))
    for name, cmd in sorted(root.commands.items()):
        table.add_row(f"🐘 [bold green]kaleem {name}[/]", cmd.get_short_help_str(limit=70))
    console.print("\n[bold]🐘 Commands[/]")
    console.print(table)
    console.print("\n[dim]Run `kaleem <command> --help` for details.[/]\n")

"""Entry point: builds the `kaleem` app and registers every command.

To add a utility:
  * single command -> write a function in kaleem/commands/<name>.py and
    register it below with app.command("<name>")(<module>.<function>)
  * group of commands (e.g. `kaleem docker ps`) -> create a typer.Typer() in
    the module and register it with app.add_typer(<module>.app, name="<name>")
"""
from typing import Optional

import typer
from typing_extensions import Annotated

from kaleem import __version__
from kaleem.commands import cpu, fuel, gpu, health, intro

app = typer.Typer(
    name="kaleem",
    help="🐘 Kaleem: the homelab command centre.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"🐘 kaleem {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        Optional[bool],
        typer.Option("--version", "-V", callback=_version_callback, is_eager=True, help="Show version and exit."),
    ] = None,
) -> None:
    """🐘 Kaleem: the homelab command centre."""


# ---- command registry -------------------------------------------------------
app.command("intro")(intro.intro)
app.command("fuel")(fuel.fuel)
app.command("health")(health.health)
app.command("cpu")(cpu.cpu)
app.command("gpu")(gpu.gpu)


if __name__ == "__main__":
    app()

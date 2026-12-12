"""Shared output helpers so every command looks and fails the same way."""
from typing import NoReturn

import typer
from rich.console import Console

console = Console()
err_console = Console(stderr=True)


def fail(message: str, code: int = 1) -> NoReturn:
    """Print an error to stderr and exit with a non-zero code."""
    err_console.print(f"[bold red]✗[/] {message}")
    raise typer.Exit(code)

"""`kaleem fuel`: today's fuel price, optionally with the previous N days."""
from enum import Enum

import typer
from rich.table import Table
from typing_extensions import Annotated

from kaleem.console import console, fail
from kaleem.services import fuel as fuel_service


class FuelType(str, Enum):
    petrol = "petrol"
    diesel = "diesel"


def _change(change: float, pct: float) -> str:
    # Price going up is bad news -> red; going down -> green.
    if change > 0:
        return f"[red]▲ {change:+.2f} ({pct:+.2f}%)[/]"
    if change < 0:
        return f"[green]▼ {change:+.2f} ({pct:+.2f}%)[/]"
    return "[dim]no change[/]"


def fuel(
    city: Annotated[
        str, typer.Argument(envvar="KALEEM_CITY", help="City name.", show_default=True)
    ] = "Chennai",
    prev: Annotated[
        int,
        typer.Option(
            "--prev", "-p", min=0, max=fuel_service.MAX_HISTORY_DAYS,
            help=f"Also show the previous N days (max {fuel_service.MAX_HISTORY_DAYS}).",
        ),
    ] = 0,
    fuel_type: Annotated[
        FuelType, typer.Option("--type", "-t", envvar="KALEEM_FUEL", help="Fuel type.")
    ] = FuelType.petrol,
) -> None:
    """Today's fuel price for a city. Use [bold]-p 7[/] for the last 7 days."""
    try:
        with console.status(f"Fetching {fuel_type.value} prices for {city.title()}…"):
            r = fuel_service.get_report(city, fuel_type.value, prev)
    except fuel_service.FuelAPIError as e:
        fail(str(e))

    console.print(
        f"\n🐘 ⛽ [bold]{r.fuel.title()}[/] in [bold cyan]{r.city}[/] on {r.today.date:%a %d %b %Y}: "
        f"[bold]₹ {r.today.price:.2f}[/]/L  {_change(r.today.change, r.today.percent)}\n"
    )

    if prev:
        table = Table(title=f"Previous {len(r.history)} days", title_justify="left")
        table.add_column("Date")
        table.add_column("Price (₹/L)", justify="right")
        table.add_column("Change", justify="right")
        for d in r.history:
            table.add_row(f"{d.date:%a %d %b %Y}", f"{d.price:.2f}", _change(d.change, d.percent))
        console.print(table)

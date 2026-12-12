"""`kaleem health`: battery + system health of the homelab server."""
import os
from typing import Optional

import typer
from rich.table import Table
from typing_extensions import Annotated

from kaleem.console import console, fail
from kaleem.services import system


def _pct_colour(pct: float, warn: float, crit: float, higher_is_bad: bool = True) -> str:
    bad = pct >= crit if higher_is_bad else pct <= crit
    meh = pct >= warn if higher_is_bad else pct <= warn
    return "red" if bad else "yellow" if meh else "green"


def _bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _duration(seconds: float) -> str:
    d, rem = divmod(int(seconds), 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return " ".join(f"{v}{u}" for v, u in ((d, "d"), (h, "h"), (m, "m")) if v) or "0m"


def health(
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Print only the battery % (for scripts / cron).")
    ] = False,
    battery_name: Annotated[
        Optional[str], typer.Option("--battery", "-b", help="Battery to read, e.g. BAT1. Default: first found.")
    ] = None,
) -> None:
    """Battery level & health plus CPU, memory, disk and uptime."""
    bat = system.battery(battery_name)

    if quiet:
        if not bat or bat.capacity is None:
            fail("No battery found under /sys/class/power_supply")
        print(bat.capacity)
        return

    t = Table(title=f"🐘 🩺 Health: {system.hostname()}", title_justify="left", show_header=False)
    t.add_column(style="bold")
    t.add_column()

    # ---- battery
    if bat:
        if bat.capacity is not None:
            c = _pct_colour(bat.capacity, 40, 20, higher_is_bad=False)
            t.add_row("Battery", f"[{c}]{bat.capacity}%[/]  ({bat.status or 'unknown'})")
        if bat.health is not None:
            c = _pct_colour(bat.health, 80, 60, higher_is_bad=False)
            t.add_row("Battery health", f"[{c}]{bat.health}%[/] of design capacity")
        if bat.cycle_count:
            t.add_row("Charge cycles", str(bat.cycle_count))
        if bat.model or bat.technology:
            t.add_row("Battery model", " · ".join(filter(None, [bat.model, bat.technology])))
    else:
        t.add_row("Battery", "[dim]not found[/]")
    ac = system.ac_online()
    if ac is not None:
        t.add_row("AC power", "[green]plugged in[/]" if ac else "[yellow]on battery[/]")

    t.add_section()

    # ---- system
    temp = system.cpu_temp()
    if temp is not None:
        t.add_row("CPU temp", f"[{_pct_colour(temp, 70, 85)}]{temp:.1f} °C[/]")
    load = system.load_avg()
    if load:
        cores = os.cpu_count() or 1
        c = _pct_colour(load[0] / cores * 100, 70, 100)
        t.add_row("Load (1/5/15m)", f"[{c}]{load[0]:.2f}[/] / {load[1]:.2f} / {load[2]:.2f}  ({cores} cores)")
    mem = system.memory()
    if mem and mem["total"]:
        used = mem["total"] - mem["available"]
        pct = used / mem["total"] * 100
        t.add_row("Memory", f"[{_pct_colour(pct, 75, 90)}]{pct:.0f}%[/]  {_bytes(used)} / {_bytes(mem['total'])}")
    du = system.disk("/")
    pct = du.used / du.total * 100
    t.add_row("Disk /", f"[{_pct_colour(pct, 75, 90)}]{pct:.0f}%[/]  {_bytes(du.used)} / {_bytes(du.total)}")
    up = system.uptime_seconds()
    if up is not None:
        t.add_row("Uptime", _duration(up))

    console.print(t)

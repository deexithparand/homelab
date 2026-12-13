"""`kaleem cpu`: how busy the CPU is, how much is left, and who is using it."""
import os

import typer
from rich.columns import Columns
from rich.console import Group
from rich.live import Live
from rich.table import Table
from rich.text import Text
from typing_extensions import Annotated

from kaleem.console import console, fail
from kaleem.fmt import bar, human_bytes, pct_colour
from kaleem.services import cpu as cpu_service
from kaleem.services import system


def _ghz(mhz: float) -> str:
    return f"{mhz / 1000:.2f} GHz"


def _render(r: cpu_service.CPUReport, group: bool, show_cores: bool) -> Group:
    i, t = r.info, r.total
    threads = len(r.per_core) or i.threads

    # ---- header line
    bits = [f"[bold]{i.model}[/]"]
    if i.physical_cores and i.physical_cores != threads:
        bits.append(f"{i.physical_cores} cores / {threads} threads")
    else:
        bits.append(f"{threads} cores")
    if i.freq_mhz:
        bits.append(f"{_ghz(i.freq_mhz)}" + (f" (max {_ghz(i.max_freq_mhz)})" if i.max_freq_mhz else ""))
    temp = system.cpu_temp()
    if temp is not None:
        bits.append(f"[{pct_colour(temp, 70, 85)}]{temp:.0f} °C[/]")
    head = Text.from_markup(f"🐘 🧠 [bold]CPU: {system.hostname()}[/]\n" + " · ".join(bits))

    # ---- used vs free summary
    used_threads = t.used / 100 * threads
    s = Table.grid(padding=(0, 2))
    s.add_column(style="bold")
    s.add_column()
    s.add_column(justify="right")
    s.add_column(style="dim")
    c = pct_colour(t.used, 60, 85)
    s.add_row("In use", bar(t.used, 36), f"[bold {c}]{t.used:.0f}%[/]",
              f"≈ {used_threads:.1f} of {threads} threads busy")
    s.add_row("Free", bar(t.idle, 36, warn=101, crit=101), f"[bold green]{t.idle:.0f}%[/]",
              f"≈ {threads - used_threads:.1f} threads idle")

    detail = Table.grid(padding=(0, 2))
    detail.add_column(style="bold")
    detail.add_column()
    detail.add_row(
        "Breakdown",
        f"apps {t.user:.0f}% · kernel {t.system:.0f}% · "
        f"[{'yellow' if t.iowait >= 10 else 'default'}]waiting on disk {t.iowait:.0f}%[/] · other {t.other:.0f}%",
    )
    load = system.load_avg()
    if load:
        lc = pct_colour(load[0] / threads * 100, 70, 100)
        verdict = "relaxed" if load[0] < threads * 0.7 else "busy" if load[0] <= threads else "overloaded, work is queuing"
        detail.add_row(
            "Load 1/5/15m",
            f"[{lc}]{load[0]:.2f}[/] / {load[1]:.2f} / {load[2]:.2f}  "
            f"[dim](≤ {threads} means no waiting · {verdict})[/]",
        )
    detail.add_row("Processes", f"{r.process_count} running  [dim](sampled over {r.interval:g}s)[/]")

    parts = [head, Text(), s, Text(), detail]

    # ---- per core
    if show_cores and r.per_core:
        cells = [
            Text.from_markup(f"[dim]{name[3:]:>3}[/] {bar(pct, 12)} [{pct_colour(pct, 60, 85)}]{pct:3.0f}%[/]")
            for name, pct in r.per_core
        ]
        parts += [Text(), Text.from_markup("[bold]Per core[/]"), Columns(cells, padding=(0, 3))]

    # ---- top processes
    if r.processes:
        tbl = Table(
            title=f"Top {len(r.processes)} {'apps' if group else 'processes'} by CPU",
            title_justify="left",
            caption="CPU % = share of the whole machine · Cores = 1.0 means one core fully busy",
            caption_justify="left",
        )
        if not group:
            tbl.add_column("PID", justify="right", style="dim")
        tbl.add_column("Process", style="bold")
        if group:
            tbl.add_column("Count", justify="right")
        tbl.add_column("User")
        tbl.add_column("CPU %", justify="right")
        tbl.add_column("", no_wrap=True)
        tbl.add_column("Cores", justify="right")
        tbl.add_column("RAM", justify="right")
        if not group:
            tbl.add_column("Command", style="dim", no_wrap=True, overflow="ellipsis", max_width=60)
        for p in r.processes:
            pc = pct_colour(p.share, 25, 50)
            row = [] if group else [str(p.pid)]
            row += [p.name] + ([str(p.count)] if group else []) + [
                p.user, f"[{pc}]{p.share:.1f}%[/]", bar(p.share, 10, warn=25, crit=50),
                f"{p.cores:.2f}", human_bytes(p.rss),
            ]
            if not group:
                row.append(p.command)
            tbl.add_row(*row)
        parts += [Text(), tbl]

    return Group(*parts)


def cpu(
    top: Annotated[int, typer.Option("--top", "-n", min=1, help="How many processes to list.")] = 10,
    interval: Annotated[
        float, typer.Option("--interval", "-i", min=0.2, max=60, help="Seconds to measure over.")
    ] = 1.0,
    group: Annotated[
        bool, typer.Option("--group", "-g", help="Add up processes with the same name (e.g. all of chrome).")
    ] = False,
    cores: Annotated[bool, typer.Option("--cores/--no-cores", "-c", help="Show the per-core bars.")] = True,
    watch: Annotated[bool, typer.Option("--watch", "-w", help="Keep refreshing, like top. Ctrl+C to stop.")] = False,
) -> None:
    """CPU in use vs free, per core, and the processes using it most."""
    if not os.path.exists("/proc/stat"):
        fail("`kaleem cpu` reads Linux /proc, so run it on the server.")

    def take():
        try:
            return cpu_service.sample(interval, top, group)
        except cpu_service.CPUUnavailable as e:
            fail(str(e))

    if not watch:
        with console.status("Measuring CPU…"):
            report = take()
        console.print(_render(report, group, cores))
        return

    try:
        with Live(console=console, screen=False, auto_refresh=False) as live:
            while True:
                live.update(_render(take(), group, cores), refresh=True)
    except KeyboardInterrupt:
        pass

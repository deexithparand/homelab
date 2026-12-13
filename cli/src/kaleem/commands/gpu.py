"""`kaleem gpu`: how busy the GPU is, how much memory is left, and who is using it."""
import time
from typing import List

import typer
from rich.console import Group
from rich.live import Live
from rich.table import Table
from rich.text import Text
from typing_extensions import Annotated

from kaleem.console import console, fail
from kaleem.fmt import bar, human_bytes, pct_colour
from kaleem.services import gpu as gpu_service
from kaleem.services import system


def _gpu_block(g: gpu_service.GPU, top: int) -> List:
    parts: List = [Text.from_markup(f"🐘 🎮 [bold]GPU {g.index}: {g.name}[/]  [dim]{g.vendor} · {g.pci}[/]")]

    s = Table.grid(padding=(0, 2))
    s.add_column(style="bold")
    s.add_column()
    s.add_column(justify="right")
    s.add_column(style="dim")

    if g.util is not None:
        c = pct_colour(g.util, 60, 85)
        s.add_row("Busy", bar(g.util, 36), f"[bold {c}]{g.util:.0f}%[/]", f"{100 - g.util:.0f}% free")
    else:
        s.add_row("Busy", "[dim]unknown[/]", "", "run with sudo for exact numbers")

    if g.vram_total:
        used = g.vram_used or 0
        pct = used / g.vram_total * 100
        c = pct_colour(pct, 75, 90)
        s.add_row(
            "VRAM", bar(pct, 36, warn=75, crit=90), f"[bold {c}]{pct:.0f}%[/]",
            f"{human_bytes(used)} used · [green]{human_bytes(g.vram_total - used)} free[/] · "
            f"{human_bytes(g.vram_total)} total",
        )
    elif g.shared_memory:
        s.add_row("VRAM", "[dim]none: integrated GPU shares system RAM (see `kaleem health`)[/]", "", "")
    if g.mem_util is not None:
        s.add_row("Mem bandwidth", bar(g.mem_util, 36), f"{g.mem_util:.0f}%", "how hard VRAM is being read/written")
    parts.append(s)

    facts = []
    if g.temp is not None:
        facts.append(f"temp [{pct_colour(g.temp, 75, 85)}]{g.temp:.0f} °C[/]")
    if g.power is not None:
        facts.append(f"power {g.power:.0f} W" + (f" / {g.power_limit:.0f} W limit" if g.power_limit else ""))
    if g.fan is not None:
        facts.append(f"fan {g.fan:.0f}%")
    if g.clock_mhz is not None:
        facts.append(f"clock {g.clock_mhz:.0f}" + (f" / {g.max_clock_mhz:.0f}" if g.max_clock_mhz else "") + " MHz")
    if facts:
        parts.append(Text.from_markup(" · ".join(facts)))
    if g.engines:
        parts.append(Text.from_markup(
            "[bold]Engines[/]  " + " · ".join(
                f"{name} [{pct_colour(v, 60, 85)}]{v:.0f}%[/]" for name, v in sorted(g.engines.items())
            ) + "  [dim](render = 3D/compute, video = encode/decode)[/]"
        ))

    procs = g.processes[:top]
    if procs:
        tbl = Table(title=f"Processes using GPU {g.index}", title_justify="left")
        tbl.add_column("PID", justify="right", style="dim")
        tbl.add_column("Process", style="bold")
        tbl.add_column("User")
        tbl.add_column("GPU %", justify="right")
        tbl.add_column("", no_wrap=True)
        tbl.add_column("VRAM" if g.vram_total else "GPU memory", justify="right")
        if g.vendor == "NVIDIA":
            tbl.add_column("Type", justify="center")
        tbl.add_column("Command", style="dim", no_wrap=True, overflow="ellipsis", max_width=60)
        for p in procs:
            util = f"[{pct_colour(p.util, 40, 75)}]{p.util:.0f}%[/]" if p.util is not None else "[dim]–[/]"
            row = [str(p.pid), p.name, p.user, util, bar(p.util or 0, 10, 40, 75),
                   human_bytes(p.vram) if p.vram else "[dim]–[/]"]
            if g.vendor == "NVIDIA":
                row.append({"C": "compute", "G": "graphics", "C+G": "both"}.get(p.kind, p.kind or "–"))
            row.append(p.command)
            tbl.add_row(*row)
        if len(g.processes) > top:
            tbl.caption = f"…and {len(g.processes) - top} more (use -n)"
        parts += [Text(), tbl]
    elif g.processes_hidden:
        parts.append(Text.from_markup(
            "[dim]Per-process usage isn't available: under WSL2 the Windows driver doesn't share it with Linux.\n"
            "The totals above still include everything, containers too.[/]"
        ))
    else:
        parts.append(Text.from_markup("[dim]No processes are using this GPU right now.[/]"))
    return parts


def _render(r: gpu_service.GPUReport, top: int) -> Group:
    parts: List = [Text.from_markup(f"[dim]Host: {system.hostname()}[/]")]
    for g in r.gpus:
        parts += [Text()] + _gpu_block(g, top)
    if r.containers:
        tbl = Table(
            title="🐳 Containers with GPU access", title_justify="left",
            caption="These can use the GPU; the GPU's totals above include their usage.",
            caption_justify="left",
        )
        tbl.add_column("Container", style="bold")
        tbl.add_column("Image", style="dim")
        tbl.add_column("GPUs", justify="center")
        tbl.add_column("Status")
        for c in r.containers:
            colour = "green" if c.status == "running" else "yellow"
            tbl.add_row(c.name, c.image, c.gpus, f"[{colour}]{c.status}[/]")
        parts += [Text(), tbl]
    elif r.containers == []:
        parts += [Text(), Text.from_markup("[dim]🐳 No running Docker containers have GPU access.[/]")]
    for n in r.notes:
        parts += [Text(), Text.from_markup(f"[yellow]ℹ[/] {n}")]
    return Group(*parts)


def gpu(
    top: Annotated[int, typer.Option("--top", "-n", min=1, help="How many processes to list per GPU.")] = 10,
    interval: Annotated[
        float, typer.Option("--interval", "-i", min=0.2, max=60, help="Seconds to measure over (AMD/Intel).")
    ] = 1.0,
    watch: Annotated[bool, typer.Option("--watch", "-w", help="Keep refreshing. Ctrl+C to stop.")] = False,
) -> None:
    """GPU busy vs free, VRAM used vs free, temp/power, and which processes use it."""
    with console.status("Looking at the GPU…"):
        report = gpu_service.sample(interval)
    if not report.gpus:
        fail("No GPU found (looked for nvidia-smi and /sys/class/drm). "
             + " ".join(report.notes))

    if not watch:
        console.print(_render(report, top))
        return

    try:
        with Live(_render(report, top), console=console, auto_refresh=False) as live:
            while True:
                start = time.monotonic()
                report = gpu_service.sample(interval)
                live.update(_render(report, top), refresh=True)
                # nvidia-smi answers instantly, so pace the loop ourselves
                time.sleep(max(0.0, interval - (time.monotonic() - start)))
    except KeyboardInterrupt:
        pass

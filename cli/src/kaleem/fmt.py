"""Small formatting helpers shared by commands (colours, sizes, bars)."""


def pct_colour(pct: float, warn: float, crit: float, higher_is_bad: bool = True) -> str:
    """green / yellow / red depending on which threshold `pct` crosses."""
    bad = pct >= crit if higher_is_bad else pct <= crit
    meh = pct >= warn if higher_is_bad else pct <= warn
    return "red" if bad else "yellow" if meh else "green"


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def bar(pct: float, width: int = 30, warn: float = 60, crit: float = 85) -> str:
    """Rich-markup usage bar, e.g. [green]████████[/][dim]░░░░░░░░[/]."""
    pct = max(0.0, min(100.0, pct))
    filled = round(pct / 100 * width)
    colour = pct_colour(pct, warn, crit)
    return f"[{colour}]{'█' * filled}[/][grey30]{'░' * (width - filled)}[/]"

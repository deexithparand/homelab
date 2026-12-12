"""Read battery and system health straight from Linux /sys and /proc.

Every reader returns None (or an empty value) when the data isn't available,
so commands degrade gracefully on machines without a battery / non-Linux.
"""
from __future__ import annotations

import os
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

POWER_SUPPLY = Path("/sys/class/power_supply")
THERMAL = Path("/sys/class/thermal")


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_int(path: Path) -> Optional[int]:
    v = _read(path)
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


@dataclass
class Battery:
    name: str
    capacity: Optional[int]          # charge level, %  (cat .../capacity)
    status: Optional[str]            # Charging / Discharging / Full / Not charging
    health: Optional[float]          # full capacity vs design capacity, %
    cycle_count: Optional[int]
    technology: Optional[str]
    model: Optional[str]


def battery(name: Optional[str] = None) -> Optional[Battery]:
    """First battery found (BAT0, BAT1, …) or the one named."""
    if name:
        candidates = [POWER_SUPPLY / name]
    else:
        candidates = sorted(POWER_SUPPLY.glob("BAT*")) if POWER_SUPPLY.exists() else []
    for p in candidates:
        if not p.exists():
            continue
        # Kernels expose either energy_* (µWh) or charge_* (µAh)
        full = _read_int(p / "energy_full") or _read_int(p / "charge_full")
        design = _read_int(p / "energy_full_design") or _read_int(p / "charge_full_design")
        cycles = _read_int(p / "cycle_count")
        return Battery(
            name=p.name,
            capacity=_read_int(p / "capacity"),
            status=_read(p / "status"),
            health=round(full / design * 100, 1) if full and design else None,
            cycle_count=cycles if cycles else None,  # many firmwares report 0 = unknown
            technology=_read(p / "technology"),
            model=" ".join(filter(None, [_read(p / "manufacturer"), _read(p / "model_name")])) or None,
        )
    return None


def ac_online() -> Optional[bool]:
    for p in POWER_SUPPLY.glob("*") if POWER_SUPPLY.exists() else []:
        if _read(p / "type") == "Mains":
            v = _read_int(p / "online")
            return bool(v) if v is not None else None
    return None


def uptime_seconds() -> Optional[float]:
    v = _read(Path("/proc/uptime"))
    return float(v.split()[0]) if v else None


def memory() -> Optional[Dict[str, int]]:
    """Total / available memory in bytes."""
    text = _read(Path("/proc/meminfo"))
    if not text:
        return None
    info = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        info[key] = int(rest.split()[0]) * 1024
    return {"total": info.get("MemTotal", 0), "available": info.get("MemAvailable", 0)}


def cpu_temp() -> Optional[float]:
    """Highest thermal zone temperature in °C."""
    temps = []
    for z in THERMAL.glob("thermal_zone*") if THERMAL.exists() else []:
        t = _read_int(z / "temp")
        if t:
            temps.append(t / 1000)
    return max(temps) if temps else None


def load_avg() -> Optional[tuple]:
    try:
        return os.getloadavg()
    except OSError:
        return None


def disk(path: str = "/"):
    return shutil.disk_usage(path)


def hostname() -> str:
    return socket.gethostname()

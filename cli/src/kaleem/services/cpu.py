"""CPU usage, overall and per process, read from Linux /proc.

Usage is measured by taking two snapshots `interval` seconds apart and
comparing them, the same way `top` does. No extra dependencies are needed.
"""
from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROC = Path("/proc")
CPU_SYS = Path("/sys/devices/system/cpu")
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


class CPUUnavailable(Exception):
    pass


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text()
    except OSError:
        return None


# ---- static info ------------------------------------------------------------

@dataclass
class CPUInfo:
    model: str
    physical_cores: Optional[int]
    threads: int
    freq_mhz: Optional[float]       # current average across cores
    max_freq_mhz: Optional[float]


def info() -> CPUInfo:
    text = _read(PROC / "cpuinfo") or ""
    model, cores = "Unknown CPU", set()
    phys = core = None
    for line in text.splitlines():
        key, _, val = (s.strip() for s in line.partition(":"))
        if key in ("model name", "Model", "Hardware") and model == "Unknown CPU":
            model = val
        elif key == "physical id":
            phys = val
        elif key == "core id":
            core = val
        elif not key and phys is not None and core is not None:
            cores.add((phys, core))
            phys = core = None
    if phys is not None and core is not None:
        cores.add((phys, core))

    if model == "Unknown CPU" and shutil.which("lscpu"):   # e.g. ARM boards
        try:
            out = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        lines = dict(line.split(":", 1) for line in out.splitlines() if ":" in line)
        name = lines.get("Model name", "").strip()
        vendor = lines.get("Vendor ID", "").strip()
        arch = lines.get("Architecture", "").strip()
        if name and name != "-":
            model = name
        elif vendor:
            model = f"{vendor} {arch} CPU".replace("  ", " ")

    cur, mx = [], []
    for c in CPU_SYS.glob("cpu[0-9]*/cpufreq"):
        v = (_read(c / "scaling_cur_freq") or "").strip()
        m = (_read(c / "cpuinfo_max_freq") or "").strip()
        if v.isdigit():
            cur.append(int(v) / 1000)
        if m.isdigit():
            mx.append(int(m) / 1000)
    return CPUInfo(
        model=" ".join(model.split()),
        physical_cores=len(cores) or None,
        threads=os.cpu_count() or 1,
        freq_mhz=sum(cur) / len(cur) if cur else None,
        max_freq_mhz=max(mx) if mx else None,
    )


# ---- snapshots ----------------------------------------------------------------

# /proc/stat columns: user nice system idle iowait irq softirq steal guest guest_nice
def _cpu_times() -> Dict[str, List[int]]:
    text = _read(PROC / "stat")
    if text is None:
        raise CPUUnavailable("Can't read /proc/stat: `kaleem cpu` needs Linux.")
    out = {}
    for line in text.splitlines():
        if line.startswith("cpu"):
            name, *vals = line.split()
            out[name] = [int(v) for v in vals[:8]]  # guest is already counted in user
    return out


@dataclass
class _Proc:
    pid: int
    name: str
    ticks: int
    rss: int
    uid: int


def _proc_snapshot() -> Dict[int, _Proc]:
    procs = {}
    for d in PROC.iterdir():
        if not d.name.isdigit():
            continue
        stat = _read(d / "stat")
        if not stat:
            continue
        # The name sits in (...) and may itself contain spaces or ')'.
        lpar, rpar = stat.find("("), stat.rfind(")")
        name = stat[lpar + 1:rpar]
        f = stat[rpar + 2:].split()
        # after the name: state(0) ppid(1) ... utime(11) stime(12) ... rss(21)
        try:
            ticks = int(f[11]) + int(f[12])
            rss = int(f[21]) * PAGE_SIZE
            uid = d.stat().st_uid
        except (IndexError, ValueError, OSError):
            continue
        procs[int(d.name)] = _Proc(int(d.name), name, ticks, rss, uid)
    return procs


# ---- results ------------------------------------------------------------------

@dataclass
class Breakdown:
    """Percentages of total CPU time over the sample window."""
    user: float
    system: float
    iowait: float
    other: float      # irq, softirq, steal, nice
    idle: float

    @property
    def used(self) -> float:
        return 100 - self.idle


@dataclass
class ProcUsage:
    pid: int
    name: str
    user: str
    cores: float          # 1.0 = one full core busy
    share: float          # % of the whole machine's CPU
    rss: int              # resident memory, bytes
    command: str
    count: int = 1        # >1 when grouped by name


@dataclass
class CPUReport:
    info: CPUInfo
    total: Breakdown
    per_core: List[Tuple[str, float]]       # ("cpu0", used %)
    processes: List[ProcUsage] = field(default_factory=list)
    process_count: int = 0
    interval: float = 1.0


def _breakdown(a: List[int], b: List[int]) -> Breakdown:
    d = [y - x for x, y in zip(a, b)]
    d += [0] * (8 - len(d))
    total = sum(d) or 1
    user, nice, system_, idle, iowait, irq, softirq, steal = d
    pct = lambda v: v / total * 100  # noqa: E731
    return Breakdown(
        user=pct(user), system=pct(system_), iowait=pct(iowait),
        other=pct(nice + irq + softirq + steal), idle=pct(idle),
    )


def _username(uid: int, cache: Dict[int, str] = {}) -> str:  # noqa: B006 - deliberate cache
    if uid not in cache:
        try:
            cache[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            cache[uid] = str(uid)
    return cache[uid]


def _cmdline(pid: int, fallback: str) -> str:
    raw = _read(PROC / str(pid) / "cmdline")
    return raw.replace("\0", " ").strip() if raw else f"[{fallback}]"


def sample(interval: float = 1.0, top: int = 10, group: bool = False) -> CPUReport:
    """Measure CPU usage over `interval` seconds."""
    t0, p0 = _cpu_times(), _proc_snapshot()
    start = time.monotonic()
    time.sleep(interval)
    t1, p1 = _cpu_times(), _proc_snapshot()
    elapsed = time.monotonic() - start

    total = _breakdown(t0["cpu"], t1["cpu"])
    per_core = sorted(
        ((n, _breakdown(t0[n], t1[n]).used) for n in t1 if n != "cpu" and n in t0),
        key=lambda x: int(x[0][3:]),
    )
    threads = len(per_core) or os.cpu_count() or 1

    usages = []
    for pid, p in p1.items():
        before = p0.get(pid)
        delta = p.ticks - before.ticks if before and before.name == p.name else 0
        cores = delta / CLK_TCK / elapsed
        usages.append(ProcUsage(
            pid=pid, name=p.name, user=_username(p.uid), cores=cores,
            share=cores / threads * 100, rss=p.rss, command="",
        ))

    if group:
        groups: Dict[str, ProcUsage] = {}
        counts = defaultdict(int)
        for u in usages:
            g = groups.setdefault(u.name, ProcUsage(0, u.name, u.user, 0, 0, 0, ""))
            g.cores += u.cores
            g.share += u.share
            g.rss += u.rss
            counts[u.name] += 1
            if u.user != g.user:
                g.user = "(many)"
        for name, g in groups.items():
            g.count = counts[name]
        usages = list(groups.values())

    usages.sort(key=lambda u: (u.cores, u.rss), reverse=True)
    usages = usages[:top]
    for u in usages:
        if not group:
            u.command = _cmdline(u.pid, u.name)

    return CPUReport(
        info=info(), total=total, per_core=per_core,
        processes=usages, process_count=len(p1), interval=interval,
    )

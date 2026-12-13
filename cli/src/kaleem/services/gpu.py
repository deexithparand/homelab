"""GPU usage, overall and per process.

* NVIDIA: asks `nvidia-smi` (ships with the driver).
* AMD / Intel: reads /sys/class/drm, plus per-process usage from the kernel's
  DRM fdinfo (/proc/<pid>/fdinfo, kernel 5.19+), which is where `nvtop` and
  `intel_gpu_top` get it too. Other users' processes are only visible as root.
"""
from __future__ import annotations

import csv
import io
import json
import os
import pwd
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DRM = Path("/sys/class/drm")
PROC = Path("/proc")
VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
# Software-only DRM devices: they show up under /sys/class/drm but are not GPUs.
VIRTUAL_DRIVERS = {"vgem", "vkms", "simpledrm", "simple-framebuffer", "efifb", "vesafb"}
# WSL2 keeps the Windows NVIDIA driver's nvidia-smi here, usually not on PATH.
WSL_NVIDIA_SMI = "/usr/lib/wsl/lib/nvidia-smi"


def is_wsl() -> bool:
    v = (_read(Path("/proc/version")) or "").lower()
    return "microsoft" in v or "wsl" in v or Path("/dev/dxg").exists()


def _nvidia_smi_path() -> Optional[str]:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    return WSL_NVIDIA_SMI if os.access(WSL_NVIDIA_SMI, os.X_OK) else None


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _num(v: Optional[str]) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def _username(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _proc_user(pid: int) -> str:
    try:
        return _username((PROC / str(pid)).stat().st_uid)
    except OSError:
        return "?"


def _proc_name(pid: int) -> str:
    return _read(PROC / str(pid) / "comm") or "?"


def _proc_cmd(pid: int) -> str:
    try:
        raw = (PROC / str(pid) / "cmdline").read_text()
    except OSError:
        return ""
    return raw.replace("\0", " ").strip()


@dataclass
class GPUProcess:
    pid: int
    name: str
    user: str
    command: str
    util: Optional[float]        # % of the GPU's busiest engine
    vram: Optional[int]          # bytes
    kind: str = ""               # NVIDIA: C = compute, G = graphics


@dataclass
class GPU:
    index: int
    name: str
    vendor: str
    util: Optional[float] = None          # % busy
    mem_util: Optional[float] = None      # % memory-controller busy (NVIDIA)
    vram_used: Optional[int] = None       # bytes
    vram_total: Optional[int] = None
    shared_memory: bool = False           # iGPU: uses system RAM, no dedicated VRAM
    temp: Optional[float] = None          # °C
    power: Optional[float] = None         # W
    power_limit: Optional[float] = None
    fan: Optional[float] = None           # %
    clock_mhz: Optional[float] = None
    max_clock_mhz: Optional[float] = None
    engines: Dict[str, float] = field(default_factory=dict)   # render/video/... %
    processes: List[GPUProcess] = field(default_factory=list)
    pci: str = ""
    processes_hidden: bool = False        # WSL2: the Windows driver doesn't share per-process info


@dataclass
class GPUContainer:
    name: str
    image: str
    status: str
    gpus: str          # "all", "1", "device 0", …


@dataclass
class GPUReport:
    gpus: List[GPU]
    notes: List[str] = field(default_factory=list)
    containers: Optional[List[GPUContainer]] = None   # None = docker not available


# ---- Docker containers with GPU access ------------------------------------------

def _docker(*args: str) -> Tuple[Optional[str], str]:
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    return (r.stdout, "") if r.returncode == 0 else (None, r.stderr.strip())


def gpu_containers() -> Tuple[Optional[List[GPUContainer]], Optional[str]]:
    """Running containers started with GPU access (--gpus, compose GPU
    reservations, or the older --runtime=nvidia). Returns (containers, note)."""
    if not shutil.which("docker"):
        return None, None
    ids, err = _docker("ps", "-q")
    if ids is None:
        if "permission denied" in err.lower():
            return None, ("Can't ask Docker which containers use the GPU: add yourself to the docker group "
                          "([bold]sudo usermod -aG docker $USER[/], then log in again).")
        return None, f"Couldn't list Docker containers: {err or 'docker ps failed'}"
    ids_list = ids.split()
    if not ids_list:
        return [], None
    out, err = _docker("inspect", *ids_list)
    if out is None:
        return None, f"Couldn't inspect Docker containers: {err}"
    found = []
    for c in json.loads(out):
        host = c.get("HostConfig") or {}
        gpus = None
        for req in host.get("DeviceRequests") or []:
            caps = [cap for group in (req.get("Capabilities") or []) for cap in group]
            if "gpu" in caps or req.get("Driver") == "nvidia":
                if req.get("DeviceIDs"):
                    gpus = "device " + ",".join(req["DeviceIDs"])
                else:
                    gpus = "all" if req.get("Count") == -1 else str(req.get("Count"))
        if gpus is None and host.get("Runtime") == "nvidia":
            env = dict(e.split("=", 1) for e in (c.get("Config") or {}).get("Env") or [] if "=" in e)
            gpus = env.get("NVIDIA_VISIBLE_DEVICES", "all")
        if gpus is None:
            continue
        state = c.get("State") or {}
        found.append(GPUContainer(
            name=c.get("Name", "").lstrip("/"),
            image=(c.get("Config") or {}).get("Image", ""),
            status=state.get("Status", ""),
            gpus=gpus,
        ))
    return sorted(found, key=lambda x: x.name), None


# ---- NVIDIA -------------------------------------------------------------------

def _smi(*args: str) -> Optional[str]:
    try:
        r = subprocess.run([_nvidia_smi_path() or "nvidia-smi", *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _nvidia() -> Tuple[List[GPU], List[str]]:
    fields = ("index,uuid,name,utilization.gpu,utilization.memory,memory.used,memory.total,"
              "temperature.gpu,power.draw,power.limit,fan.speed,clocks.gr,clocks.max.gr,pci.bus_id")
    out = _smi(f"--query-gpu={fields}", "--format=csv,noheader,nounits")
    if out is None:
        return [], ["nvidia-smi is installed but failed: is the NVIDIA driver loaded?"]
    gpus, by_uuid, by_index = [], {}, {}
    for row in csv.reader(io.StringIO(out)):
        if not row:
            continue
        r = [c.strip() for c in row]
        n = lambda i: _num(r[i]) if r[i] not in ("[N/A]", "N/A", "[Not Supported]") else None  # noqa: E731
        mib = lambda i: int(n(i) * 1024 * 1024) if n(i) is not None else None  # noqa: E731
        g = GPU(
            index=int(r[0]), name=r[2], vendor="NVIDIA", util=n(3), mem_util=n(4),
            vram_used=mib(5), vram_total=mib(6), temp=n(7), power=n(8), power_limit=n(9),
            fan=n(10), clock_mhz=n(11), max_clock_mhz=n(12), pci=r[13],
        )
        gpus.append(g)
        by_uuid[r[1]] = by_index[g.index] = g

    # Per-process: `pmon` gives SM % and memory for both compute and graphics apps.
    procs: Dict[Tuple[int, int], GPUProcess] = {}
    pmon = _smi("pmon", "-c", "1", "-s", "um")
    if pmon:
        header: List[str] = []
        for line in pmon.splitlines():
            parts = line.split()
            if line.startswith("#"):
                if not header:
                    header = [p.lower() for p in parts[1:]]
                continue
            if not header or len(parts) < len(header):
                continue
            row = dict(zip(header, parts))
            if not row.get("pid", "-").isdigit():
                continue
            pid, idx = int(row["pid"]), int(row.get("gpu", 0))
            fb = _num(row.get("fb")) if row.get("fb", "-") != "-" else None
            procs[(idx, pid)] = GPUProcess(
                pid=pid, name=_proc_name(pid) if (PROC / str(pid)).exists() else row.get("command", "?"),
                user=_proc_user(pid), command=_proc_cmd(pid),
                util=_num(row.get("sm")) if row.get("sm", "-") != "-" else None,
                vram=int(fb * 1024 * 1024) if fb is not None else None,
                kind=row.get("type", ""),
            )

    # Fallback / fill-in memory numbers from the compute-apps list.
    apps = _smi("--query-compute-apps=gpu_uuid,pid,used_memory", "--format=csv,noheader,nounits")
    for row in csv.reader(io.StringIO(apps or "")):
        if len(row) < 3 or not row[1].strip().isdigit():
            continue
        g = by_uuid.get(row[0].strip())
        if not g:
            continue
        pid = int(row[1])
        mem = _num(row[2].strip())
        p = procs.get((g.index, pid))
        if p is None:
            procs[(g.index, pid)] = GPUProcess(
                pid=pid, name=_proc_name(pid), user=_proc_user(pid), command=_proc_cmd(pid),
                util=None, vram=int(mem * 1024 * 1024) if mem is not None else None, kind="C",
            )
        elif p.vram is None and mem is not None:
            p.vram = int(mem * 1024 * 1024)

    for (idx, _), p in procs.items():
        if idx in by_index:
            by_index[idx].processes.append(p)
    return gpus, []


# ---- AMD / Intel via sysfs + DRM fdinfo -------------------------------------

def _drm_cards() -> List[Path]:
    if not DRM.exists():
        return []
    cards = [c for c in DRM.iterdir() if c.name.startswith("card") and c.name[4:].isdigit()]
    return sorted(cards, key=lambda c: int(c.name[4:]))


def _lspci_name(slot: str) -> Optional[str]:
    if not shutil.which("lspci"):
        return None
    try:
        out = subprocess.run(["lspci", "-s", slot], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    # "00:02.0 VGA compatible controller: Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics] (rev 0c)"
    _, _, name = out.strip().partition(": ")
    return name.split(" (rev")[0] or None


def _hwmon(dev: Path) -> Tuple[Optional[float], Optional[float]]:
    """(temp °C, power W) from the device's hwmon, if it exposes one."""
    for h in sorted(dev.glob("hwmon/hwmon*")):
        t = _num(_read(h / "temp1_input"))
        p = _num(_read(h / "power1_average")) or _num(_read(h / "power1_input"))
        return (t / 1000 if t else None), (p / 1_000_000 if p else None)
    return None, None


@dataclass
class _Client:
    pdev: str
    pid: int
    engines: Dict[str, int]          # engine -> busy ns (cumulative)
    capacity: Dict[str, int]         # engine -> number of such engines
    memory: int                      # bytes resident / in use


def _parse_fdinfo(text: str) -> Optional[Tuple[str, str, _Client]]:
    kv = {}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        kv[k.strip()] = v.strip()
    if "drm-driver" not in kv or "drm-client-id" not in kv:
        return None
    engines: Dict[str, int] = {}
    capacity: Dict[str, int] = {}
    mem = {"drm-resident-": 0, "drm-memory-": 0, "drm-total-": 0}
    for k, v in kv.items():
        if k.startswith("drm-engine-capacity-"):
            capacity[k[len("drm-engine-capacity-"):]] = int(_num(v) or 1)
        elif k.startswith("drm-engine-"):
            engines[k[len("drm-engine-"):]] = int((_num(v.split()[0]) or 0))
        elif k.startswith(("drm-resident-", "drm-memory-", "drm-total-")):
            amount, _, unit = v.partition(" ")
            b = int(_num(amount) or 0) * {"KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3}.get(unit, 1)
            mem[next(p for p in mem if k.startswith(p))] += b
    # Drivers report the same memory under several keys; take the most specific one.
    memory = mem["drm-resident-"] or mem["drm-memory-"] or mem["drm-total-"]
    pdev = kv.get("drm-pdev", "")
    return pdev, kv["drm-client-id"], _Client(pdev, 0, engines, capacity, memory)


def _drm_clients() -> Tuple[Dict[Tuple[str, str], _Client], bool]:
    """All open DRM clients keyed by (pci device, client id). Bool = some pids were unreadable."""
    clients: Dict[Tuple[str, str], _Client] = {}
    denied = False
    for d in PROC.iterdir():
        if not d.name.isdigit():
            continue
        try:
            fds = list((d / "fd").iterdir())
        except OSError:
            denied = True
            continue
        for fd in fds:
            try:
                if not os.readlink(fd).startswith("/dev/dri/"):
                    continue
                text = (d / "fdinfo" / fd.name).read_text()
            except OSError:
                continue
            parsed = _parse_fdinfo(text)
            if parsed:
                pdev, cid, c = parsed
                c.pid = int(d.name)
                clients.setdefault((pdev, cid), c)   # same client shows up once per dup'ed fd
    return clients, denied


def _sysfs_gpus(interval: float, skip_nvidia: bool) -> Tuple[List[GPU], List[str]]:
    notes: List[str] = []
    gpus: List[GPU] = []
    by_pdev: Dict[str, GPU] = {}
    for card in _drm_cards():
        dev = card / "device"
        if not dev.exists():
            continue
        driver = os.path.basename(os.path.realpath(dev / "driver")) if (dev / "driver").exists() else ""
        devname = os.path.basename(os.path.realpath(dev)).split(".")[0]   # "vgem", "simple-framebuffer"
        vendor_id = _read(dev / "vendor")
        if driver in VIRTUAL_DRIVERS or devname in VIRTUAL_DRIVERS or (not vendor_id and not driver):
            continue   # e.g. vgem on WSL2: a software device, not a GPU
        vendor = VENDORS.get(vendor_id or "", "Unknown")
        if vendor == "NVIDIA" and skip_nvidia:
            continue   # already covered by nvidia-smi
        slot = os.path.basename(os.path.realpath(dev))
        fallback = f"{vendor} GPU" if vendor != "Unknown" else f"GPU ({driver or 'unknown driver'})"
        g = GPU(index=len(gpus), name=_lspci_name(slot) or fallback, vendor=vendor, pci=slot)
        g.temp, g.power = _hwmon(dev)
        if vendor == "AMD":
            g.util = _num(_read(dev / "gpu_busy_percent"))
            used, total = _num(_read(dev / "mem_info_vram_used")), _num(_read(dev / "mem_info_vram_total"))
            if total and total > 512 * 1024 * 1024:
                g.vram_used, g.vram_total = int(used or 0), int(total)
            else:   # APU: tiny carve-out, real memory is system RAM (GTT)
                g.shared_memory = True
        else:
            g.shared_memory = vendor == "Intel"
            # i915 exposes clocks on the card, xe under gt*/freq0
            g.clock_mhz = _num(_read(card / "gt_cur_freq_mhz")) or _num(_read(card / "device/tile0/gt0/freq0/cur_freq"))
            g.max_clock_mhz = _num(_read(card / "gt_max_freq_mhz")) or _num(_read(card / "device/tile0/gt0/freq0/max_freq"))
        gpus.append(g)
        by_pdev[slot] = g

    if not gpus:
        return gpus, notes

    # Two fdinfo snapshots -> per-process and per-engine busy %.
    c0, _ = _drm_clients()
    start = time.monotonic()
    time.sleep(interval)
    c1, denied = _drm_clients()
    elapsed_ns = (time.monotonic() - start) * 1e9

    engine_busy: Dict[str, Dict[str, float]] = {}
    per_proc: Dict[Tuple[str, int], GPUProcess] = {}
    for key, c in c1.items():
        g = by_pdev.get(c.pdev) or (gpus[0] if len(gpus) == 1 else None)
        if g is None:
            continue
        before = c0.get(key)
        busiest = 0.0
        for eng, ns in c.engines.items():
            delta = ns - (before.engines.get(eng, ns) if before else ns)
            pct = max(0.0, delta / elapsed_ns / c.capacity.get(eng, 1) * 100)
            engine_busy.setdefault(g.pci, {}).setdefault(eng, 0.0)
            engine_busy[g.pci][eng] += pct
            busiest = max(busiest, pct)
        p = per_proc.get((g.pci, c.pid))
        if p is None:
            p = per_proc[(g.pci, c.pid)] = GPUProcess(
                pid=c.pid, name=_proc_name(c.pid), user=_proc_user(c.pid),
                command=_proc_cmd(c.pid), util=0.0, vram=0,
            )
        p.util = (p.util or 0) + busiest
        p.vram = (p.vram or 0) + c.memory

    for g in gpus:
        g.engines = {e: min(100.0, v) for e, v in engine_busy.get(g.pci, {}).items()}
        if g.util is None and g.engines:
            g.util = max(g.engines.values())
        g.processes = [p for (pci, _), p in per_proc.items() if pci == g.pci]
        if g.util is None and not g.engines:
            g.util = 0.0 if not denied else None

    if denied and os.geteuid() != 0:
        notes.append("Only your own processes are visible. Run with sudo to see every process: "
                     "[bold]sudo $(which kaleem) gpu[/]")
    if not c1 and any(g.vendor == "Intel" for g in gpus):
        notes.append("No process has the GPU open right now (idle), or the kernel is older than 5.19 "
                     "and doesn't report per-process GPU usage.")
    return gpus, notes


# ---- entry point ------------------------------------------------------------------

def sample(interval: float = 1.0) -> GPUReport:
    gpus: List[GPU] = []
    notes: List[str] = []
    if _nvidia_smi_path():
        g, n = _nvidia()
        if is_wsl():
            for x in g:
                x.processes_hidden = not x.processes
        gpus += g
        notes += n
    g, n = _sysfs_gpus(interval, skip_nvidia=bool(gpus))
    for x in g:
        x.index = len(gpus)
        gpus.append(x)
    notes += n
    if not gpus and is_wsl():
        notes.append(
            "This looks like WSL2 (Linux running inside Windows). WSL only lets Linux see NVIDIA GPUs, "
            f"through {WSL_NVIDIA_SMI}, and that isn't there. Intel/AMD GPU usage is only visible "
            "from Windows (Task Manager > Performance > GPU)."
        )
    for x in gpus:
        x.processes.sort(key=lambda p: ((p.util or 0), (p.vram or 0)), reverse=True)
    containers, note = gpu_containers() if gpus else (None, None)
    if note:
        notes.append(note)
    return GPUReport(gpus=gpus, notes=notes, containers=containers)

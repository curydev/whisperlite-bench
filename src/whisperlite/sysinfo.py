"""Hardware and environment facts recorded with every measurement."""

import os
import platform
from pathlib import Path

import psutil

_CGROUP_FILES = [
    Path("/sys/fs/cgroup/memory.max"),  # cgroup v2
    Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),  # cgroup v1
]


def cgroup_memory_limit(files=_CGROUP_FILES):
    """Container memory limit in bytes, or None when unlimited / not in a cgroup."""
    for f in files:
        try:
            raw = Path(f).read_text().strip()
        except OSError:
            continue
        if raw == "max":
            return None
        value = int(raw)
        # cgroup v1 reports a huge number when unlimited
        return value if value < 1 << 60 else None
    return None


def in_docker() -> bool:
    return Path("/.dockerenv").exists()


def macos_memory_level():
    """Share of memory macOS itself counts as available (0-1), the figure
    `memory_pressure` prints as "free percentage". psutil only counts free and
    inactive pages, but macOS also hands over memory it can compress or page
    out, so on a busy 8GB Mac psutil reports ~1.5GB where macOS reports ~4GB."""
    import subprocess

    try:
        out = subprocess.run(["sysctl", "-n", "kern.memorystatus_level"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        level = int(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return level / 100 if 0 <= level <= 100 else None


def available_memory() -> int:
    """Memory a new process can use: the smaller of free RAM and the container limit.
    On macOS, the larger of psutil's figure and macOS's own memory level."""
    vm = psutil.virtual_memory()
    avail = vm.available
    if platform.system() == "Darwin":
        level = macos_memory_level()
        if level is not None:
            avail = max(avail, int(vm.total * level))
    limit = cgroup_memory_limit()
    if limit is not None:
        used = psutil.Process().memory_info().rss
        avail = min(avail, max(limit - used, 0))
    return avail


def hostname() -> str:
    """Name of the physical PC. Inside Docker the hostname is a random
    container id, so the host passes its own name in WHISPERLITE_HOST."""
    return os.environ.get("WHISPERLITE_HOST") or platform.node()


def default_threads() -> int:
    return psutil.cpu_count(logical=False) or os.cpu_count() or 1


def cpu_name() -> str:
    """Marketing name of the CPU (platform.processor() is just "arm" on a Mac)."""
    import subprocess
    import sys

    try:
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                  capture_output=True, text=True, timeout=5).stdout.strip()
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        if sys.platform.startswith("linux"):
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or platform.machine()


def collect() -> dict:
    vm = psutil.virtual_memory()
    return {
        "hostname": hostname(),
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "cpu": cpu_name(),
        "physical_cores": psutil.cpu_count(logical=False),
        "logical_cores": psutil.cpu_count(logical=True),
        "total_ram_gb": round(vm.total / 2**30, 2),
        "available_ram_gb": round(available_memory() / 2**30, 2),
        "docker": in_docker(),
        "python": platform.python_version(),
    }

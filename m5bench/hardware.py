"""macOS Apple-Silicon hardware probing and host-health telemetry.

All probes shell out to stock macOS tools (``sysctl``, ``vm_stat``, ``pmset``,
``sw_vers``) so the harness has no third-party dependencies for telemetry.
Parsers are pure functions over the tool output so they are unit-testable on
any platform.
"""
from __future__ import annotations

import dataclasses
import platform
import re
import subprocess
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

GIB = 1024**3
MIB = 1024**2

DEFAULT_PANIC_DIRS: tuple[Path, ...] = (Path("/Library/Logs/DiagnosticReports"),)
PANIC_GLOBS: tuple[str, ...] = ("panic-full-*", "*.panic")

# kern.memorystatus_vm_pressure_level: 1 = normal, 2 = warn, 4 = critical.
_VM_PRESSURE_LEVELS = {1: "normal", 2: "warn", 4: "critical"}


class HostHealthError(RuntimeError):
    """Raised when the host is not in a state where benchmarking is safe."""


class HostHealthWarning(UserWarning):
    """Non-fatal host-health condition (e.g. running on battery)."""


# ---------------------------------------------------------------------------
# Command helpers
# ---------------------------------------------------------------------------


def run_cmd(args: list[str], timeout: float = 10.0) -> str:
    """Run a command and return stdout, or "" on any failure."""
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def sysctl(name: str) -> str:
    return run_cmd(["sysctl", "-n", name]).strip()


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(value.strip())
    except (ValueError, AttributeError):
        return default


# ---------------------------------------------------------------------------
# Pure parsers
# ---------------------------------------------------------------------------


_SIZE_RE = re.compile(r"(\w+)\s*=\s*([\d.]+)([KMGT])", re.IGNORECASE)
_SIZE_MULT_MB = {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024.0}


def parse_swapusage(text: str) -> dict[str, float]:
    """Parse ``sysctl vm.swapusage`` → {total_mb, used_mb, free_mb}.

    Example input: ``total = 1024.00M  used = 191.56M  free = 832.44M  (encrypted)``
    """
    out = {"total_mb": 0.0, "used_mb": 0.0, "free_mb": 0.0}
    for key, num, unit in _SIZE_RE.findall(text or ""):
        k = f"{key.lower()}_mb"
        if k in out:
            out[k] = float(num) * _SIZE_MULT_MB[unit.upper()]
    return out


_VM_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")
_VM_LINE_RE = re.compile(r'^"?([^":]+)"?:\s+(\d+)\.?\s*$')


def parse_vm_stat(text: str) -> dict[str, float]:
    """Parse ``vm_stat`` output into GB figures.

    Returns wired_gb, free_gb, active_gb, inactive_gb, speculative_gb,
    compressed_gb (pages *occupied by* the compressor, i.e. physical RAM it
    uses), compressor_stored_gb (logical bytes stored), page_size and raw
    page counts under ``pages``.
    """
    text = text or ""
    m = _VM_PAGE_SIZE_RE.search(text)
    page_size = int(m.group(1)) if m else 16384
    pages: dict[str, int] = {}
    for line in text.splitlines():
        lm = _VM_LINE_RE.match(line.strip())
        if lm:
            pages[lm.group(1).strip()] = int(lm.group(2))

    def gb(key: str) -> float:
        return pages.get(key, 0) * page_size / GIB

    return {
        "page_size": float(page_size),
        "wired_gb": gb("Pages wired down"),
        "free_gb": gb("Pages free"),
        "active_gb": gb("Pages active"),
        "inactive_gb": gb("Pages inactive"),
        "speculative_gb": gb("Pages speculative"),
        "compressed_gb": gb("Pages occupied by compressor"),
        "compressor_stored_gb": gb("Pages stored in compressor"),
        "pages": pages,  # type: ignore[dict-item]
    }


_BATT_PCT_RE = re.compile(r"(\d+)%")


def parse_pmset_batt(text: str) -> dict[str, Any]:
    """Parse ``pmset -g batt`` → {ac_power, source, battery_percent, charging}."""
    text = text or ""
    m = re.search(r"Now drawing from '([^']+)'", text)
    source = m.group(1) if m else "unknown"
    pct = _BATT_PCT_RE.search(text)
    lowered = text.lower()
    return {
        "source": source,
        "ac_power": source == "AC Power" or (source == "unknown" and not text),
        "battery_percent": int(pct.group(1)) if pct else None,
        "charging": "charging;" in lowered and "discharging" not in lowered,
    }


def parse_sw_vers(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


# ---------------------------------------------------------------------------
# Memory snapshots
# ---------------------------------------------------------------------------


@dataclass
class MemSnapshot:
    ts: float
    wired_gb: float
    free_gb: float
    active_gb: float
    inactive_gb: float
    compressed_gb: float
    swap_used_mb: float
    swap_total_mb: float
    vm_pressure: str = "normal"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _vm_pressure_level() -> str:
    raw = sysctl("kern.memorystatus_vm_pressure_level")
    return _VM_PRESSURE_LEVELS.get(_to_int(raw, 1), "normal")


def capture_mem_snapshot() -> MemSnapshot:
    """Capture wired/free/active/compressed RAM and swap usage right now."""
    vm = parse_vm_stat(run_cmd(["vm_stat"]))
    swap = parse_swapusage(sysctl("vm.swapusage"))
    return MemSnapshot(
        ts=time.time(),
        wired_gb=vm["wired_gb"],
        free_gb=vm["free_gb"],
        active_gb=vm["active_gb"],
        inactive_gb=vm["inactive_gb"],
        compressed_gb=vm["compressed_gb"],
        swap_used_mb=swap["used_mb"],
        swap_total_mb=swap["total_mb"],
        vm_pressure=_vm_pressure_level(),
    )


def compute_swap_delta_mb(before: MemSnapshot, after: MemSnapshot) -> float:
    """Swap growth between two snapshots in MB (never negative).

    A shrinking swap file is reported as 0: the invariant we care about is
    "the benchmark did not push the host into swap".
    """
    return round(max(0.0, after.swap_used_mb - before.swap_used_mb), 2)


# ---------------------------------------------------------------------------
# Panics, power, host info
# ---------------------------------------------------------------------------


def panic_count(dirs: tuple[Path, ...] | list[Path] | None = None) -> int:
    """Count kernel panic reports (``panic-full-*`` / ``*.panic``)."""
    seen: set[Path] = set()
    for d in dirs if dirs is not None else DEFAULT_PANIC_DIRS:
        d = Path(d)
        if not d.is_dir():
            continue
        for pattern in PANIC_GLOBS:
            try:
                seen.update(p for p in d.glob(pattern) if p.is_file())
            except OSError:
                continue
    return len(seen)


def power_status() -> dict[str, Any]:
    return parse_pmset_batt(run_cmd(["pmset", "-g", "batt"]))


def detect_wired_limits() -> tuple[float, float]:
    """Return ``(metal_cap_gib, healthy_wired_gb)`` from ``iogpu.wired_limit_mb``.

    Defaults to ``51200 MiB`` -> ``(50.0, 47.5)`` when unset or non-positive.
    At ``52 GiB``+ (``>= 51.5``), preserves a 3.0 GiB spike cushion
    (e.g. ``53248 MiB`` -> ``(52.0, 49.0)``).
    """
    mb = _to_int(sysctl("iogpu.wired_limit_mb"), 51200)
    if mb <= 0:
        mb = 51200
    metal_cap_gib = round(mb / 1024.0, 2)
    healthy_wired_gb = round(metal_cap_gib - 3.0, 2) if metal_cap_gib >= 51.5 else 47.5
    return metal_cap_gib, healthy_wired_gb


def probe_hardware() -> dict[str, Any]:
    """Return a static description of the host for Model Cards / doctor."""
    chip = sysctl("machdep.cpu.brand_string") or platform.processor() or "unknown"
    memsize = _to_int(sysctl("hw.memsize"))
    wired_limit_mb = _to_int(sysctl("iogpu.wired_limit_mb"))
    metal_cap_gib, healthy_wired_gb = detect_wired_limits()
    sw = parse_sw_vers(run_cmd(["sw_vers"]))
    swap = parse_swapusage(sysctl("vm.swapusage"))
    vm = parse_vm_stat(run_cmd(["vm_stat"]))
    return {
        "chip": chip,
        "hw_model": sysctl("hw.model") or "unknown",
        "perf_cores": _to_int(sysctl("hw.perflevel0.physicalcpu")),
        "eff_cores": _to_int(sysctl("hw.perflevel1.physicalcpu")),
        "memory_bytes": memsize,
        "memory_gb": round(memsize / GIB, 1) if memsize else 0.0,
        # 0 means "macOS default" (roughly 2/3–3/4 of RAM).
        "iogpu_wired_limit_mb": wired_limit_mb,
        "metal_wired_limit_gb": round(wired_limit_mb / 1024, 2) if wired_limit_mb else None,
        "metal_wired_cap_gb": metal_cap_gib,
        "healthy_wired_gb": healthy_wired_gb,
        "os_name": sw.get("ProductName", platform.system()),
        "os_version": sw.get("ProductVersion", platform.mac_ver()[0] or ""),
        "os_build": sw.get("BuildVersion", ""),
        "swap_total_mb": swap["total_mb"],
        "swap_used_mb": swap["used_mb"],
        "wired_gb": round(vm["wired_gb"], 2),
        "free_gb": round(vm["free_gb"], 2),
        "active_gb": round(vm["active_gb"], 2),
        "compressed_gb": round(vm["compressed_gb"], 2),
        "power": power_status(),
        "panic_count": panic_count(),
    }


def assert_healthy_host(
    *,
    baseline_panics: int = 0,
    panic_dirs: tuple[Path, ...] | list[Path] | None = None,
    power: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pre-flight gate: warn when on battery, raise when panics exceed baseline.

    ``baseline_panics`` defaults to 0, i.e. any panic report on disk blocks the
    run until it has been investigated and archived.
    """
    pw = power if power is not None else power_status()
    if not pw.get("ac_power", False):
        warnings.warn(
            f"Host is not on AC power (source={pw.get('source')!r}); "
            "throughput numbers may be throttled and are not publishable.",
            HostHealthWarning,
            stacklevel=2,
        )
    panics = panic_count(panic_dirs)
    if panics > baseline_panics:
        raise HostHealthError(
            f"{panics} kernel panic report(s) found (baseline {baseline_panics}); "
            "investigate /Library/Logs/DiagnosticReports before benchmarking."
        )
    return {"ac_power": bool(pw.get("ac_power")), "panics": panics, "power": pw}

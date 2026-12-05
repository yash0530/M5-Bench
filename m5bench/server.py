"""Isolated oMLX server lifecycle management + admin API / log telemetry.

Every benchmark run gets its own throwaway oMLX base path (settings,
model_settings, logs, SSD cache) so the user's ``~/.omlx`` is never read or
mutated and arms cannot contaminate each other's caches.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .schema import ModelSpec

OMLX_CLI = Path("/Applications/oMLX.app/Contents/MacOS/omlx-cli")
DEFAULT_BASE_DIR = Path("/tmp/m5bench-omlx-base")

# oMLX file-format versions (omlx/model_settings.py, omlx/settings.py).
MODEL_SETTINGS_VERSION = 3
GLOBAL_SETTINGS_VERSION = "1.0"


class OMLXServerError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------

MTP_PARKED_MARKER = "Lightning MTP batch parked"
PRESSURE_SHRINK_MARKER = "Shrank shared hot cache under memory pressure"
ADMISSION_STALL_MARKER = "Memory admission stalled"
PREFILL_THROTTLED_MARKER = "Prefill throttled"
# e.g. "MTP[req-1] finish=stop tokens=312 cycles=140 tok/cycle=2.23 accept=171/280 (61.1%)"
MTP_ACCEPT_RE = re.compile(
    r"MTP\[(?P<uid>[^\]]*)\]\s+finish=(?P<finish>\S+)\s+tokens=(?P<tokens>\d+)"
    r"\s+cycles=(?P<cycles>\d+).*?accept=(?P<acc>\d+)/(?P<drafted>\d+)"
)


@dataclass
class LogEvents:
    mtp_parked: int = 0
    pressure_shrink_events: int = 0
    admission_stalls: int = 0
    prefill_throttled_events: int = 0
    mtp_sequences: int = 0
    mtp_accepted: int = 0
    mtp_drafted: int = 0
    mtp_tokens: int = 0
    mtp_cycles: int = 0
    lines: list[str] = field(default_factory=list)

    @property
    def mtp_acceptance_rate(self) -> float | None:
        return self.mtp_accepted / self.mtp_drafted if self.mtp_drafted else None

    @property
    def mtp_tokens_per_cycle(self) -> float | None:
        return self.mtp_tokens / self.mtp_cycles if self.mtp_cycles else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mtp_parked": self.mtp_parked,
            "pressure_shrink_events": self.pressure_shrink_events,
            "admission_stalls": self.admission_stalls,
            "prefill_throttled_events": self.prefill_throttled_events,
            "mtp_sequences": self.mtp_sequences,
            "mtp_accepted": self.mtp_accepted,
            "mtp_drafted": self.mtp_drafted,
            "mtp_acceptance_rate": self.mtp_acceptance_rate,
            "mtp_tokens_per_cycle": self.mtp_tokens_per_cycle,
        }


def parse_log_events(text: str, keep_lines: bool = True) -> LogEvents:
    """Count oMLX health/MTP events in a chunk of ``server.log`` text."""
    ev = LogEvents()
    for line in (text or "").splitlines():
        hit = False
        if MTP_PARKED_MARKER in line:
            ev.mtp_parked += 1
            hit = True
        if PRESSURE_SHRINK_MARKER in line:
            ev.pressure_shrink_events += 1
            hit = True
        if ADMISSION_STALL_MARKER in line:
            ev.admission_stalls += 1
            hit = True
        if PREFILL_THROTTLED_MARKER in line:
            ev.prefill_throttled_events += 1
            hit = True
        m = MTP_ACCEPT_RE.search(line)
        if m:
            ev.mtp_sequences += 1
            ev.mtp_accepted += int(m.group("acc"))
            ev.mtp_drafted += int(m.group("drafted"))
            ev.mtp_tokens += int(m.group("tokens"))
            ev.mtp_cycles += int(m.group("cycles"))
            hit = True
        if hit and keep_lines:
            ev.lines.append(line.strip())
    return ev


# ---------------------------------------------------------------------------
# Admin-stats helpers (pure)
# ---------------------------------------------------------------------------

CACHE_COUNTER_FIELDS = (
    "hot_cache_hits",
    "hot_cache_evictions",
    "hot_cache_promotions",
    "hot_cache_promotion_failures",
    "hits",
    "misses",
    "evictions",
    "saves",
    "loads",
    "errors",
    "ssd_write_drops",
    "ssd_inline_write_fallbacks",
    "gdn_checkpoint_loads",
    "gdn_checkpoint_walkbacks",
)
CACHE_GAUGE_FIELDS = (
    "hot_cache_size_bytes",
    "hot_cache_max_bytes",
    "hot_cache_entries",
    "num_files",
    "total_size_bytes",
)


def cache_counters_from_stats(stats: dict[str, Any], model_id: str | None = None) -> dict[str, int]:
    """Flatten ``GET /admin/api/stats`` → ``runtime_cache.models[*]`` counters.

    Sums across models unless ``model_id`` is given. Missing fields are 0.
    """
    rc = (stats or {}).get("runtime_cache") or {}
    rows = [m for m in rc.get("models", []) if model_id is None or m.get("id") == model_id]
    out = {k: 0 for k in CACHE_COUNTER_FIELDS + CACHE_GAUGE_FIELDS}
    for row in rows:
        for k in CACHE_COUNTER_FIELDS + CACHE_GAUGE_FIELDS:
            try:
                v = int(row.get(k, 0) or 0)
            except (TypeError, ValueError):
                v = 0
            out[k] = max(out[k], v) if k == "hot_cache_max_bytes" else out[k] + v
    if not rows:
        out["hot_cache_max_bytes"] = int(rc.get("hot_cache_max_bytes", 0) or 0)
        out["hot_cache_size_bytes"] = int(rc.get("hot_cache_size_bytes", 0) or 0)
    return out


def counter_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """after - before for monotonic counters (clamped ≥ 0 in case of resets)."""
    return {k: max(0, int(after.get(k, 0)) - int(before.get(k, 0))) for k in CACHE_COUNTER_FIELDS}


PRESSURE_RANK = {"normal": 0, "soft": 1, "hard": 2}


def normalize_pressure(level: str | None) -> str:
    """Map oMLX enforcer (ok/soft/hard) and kernel (normal/warn/critical) levels."""
    lv = (level or "ok").strip().lower()
    if lv in ("ok", "normal", "none", ""):
        return "normal"
    if lv in ("soft", "warn", "warning"):
        return "soft"
    return "hard"


def max_pressure(*levels: str | None) -> str:
    best = "normal"
    for lv in levels:
        n = normalize_pressure(lv)
        if PRESSURE_RANK[n] > PRESSURE_RANK[best]:
            best = n
    return best


def pressure_from_activity(activity: dict[str, Any]) -> str:
    am = (activity or {}).get("active_models") or {}
    return normalize_pressure((am.get("memory_pressure") or {}).get("pressure_level"))


def footprint_gb_from_activity(activity: dict[str, Any]) -> float:
    am = (activity or {}).get("active_models") or {}
    mp = am.get("memory_pressure") or {}
    used = mp.get("current_bytes") if mp.get("enabled") else None
    if not used:
        used = am.get("model_memory_used", 0) or 0
    return float(used) / 1024**3


# ---------------------------------------------------------------------------
# Config generation (pure)
# ---------------------------------------------------------------------------


def build_model_settings(spec: ModelSpec) -> dict[str, Any]:
    """Per-model settings entry for oMLX ``model_settings.json``."""
    return {
        "trust_remote_code": spec.trust_remote_code,
        "qwen4_ple_ssd_offload": spec.qwen4_ple_ssd_offload,
        "mtp_enabled": spec.mtp_enabled,
        "mtp_fixed_depth": spec.mtp_fixed_depth,
        "a8_prefill_enabled": spec.a8_prefill_enabled,
        "turboquant_kv_enabled": spec.turboquant_kv_enabled,
        "temperature": spec.temperature,
        "top_p": spec.top_p,
        "top_k": spec.top_k,
        "min_p": spec.min_p,
        "presence_penalty": spec.presence_penalty,
        "repetition_penalty": spec.repetition_penalty,
        "preserve_thinking": spec.preserve_thinking,
        "force_sampling": False,
        "is_pinned": True,
    }


def build_global_settings(
    *,
    base_path: Path,
    host: str,
    port: int,
    ssd_cache_dir: Path,
    hot_cache_max_size: str,
    paged_ssd_cache_max_size: str,
    hot_cache_write_through: bool,
    max_concurrent_requests: int,
    log_level: str = "info",
) -> dict[str, Any]:
    return {
        "version": GLOBAL_SETTINGS_VERSION,
        "base_path": str(base_path),
        "server": {"host": host, "port": port, "log_level": log_level},
        "scheduler": {"max_concurrent_requests": max_concurrent_requests},
        "cache": {
            "enabled": True,
            "ssd_cache_dir": str(ssd_cache_dir),
            "ssd_cache_max_size": paged_ssd_cache_max_size,
            "hot_cache_max_size": hot_cache_max_size,
            "hot_cache_write_through": hot_cache_write_through,
        },
        "auth": {"skip_api_key_verification": True},
    }


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) != 0


# ---------------------------------------------------------------------------
# Server manager
# ---------------------------------------------------------------------------


class OMLXServerManager:
    """Start, health-check, preload and tear down one isolated oMLX server."""

    host = "127.0.0.1"

    def __init__(
        self,
        spec: ModelSpec,
        port: int = 8099,
        base_dir: Path = DEFAULT_BASE_DIR,
        *,
        hot_cache_max_size: str | None = None,
        paged_ssd_cache_max_size: str | None = None,
        max_concurrent_requests: int | None = None,
        omlx_cli: Path = OMLX_CLI,
        log_level: str = "info",
        health_timeout_s: float = 180.0,
        load_timeout_s: float = 900.0,
        extra_args: list[str] | None = None,
    ) -> None:
        self.spec = spec
        self.port = port
        self.base_dir = Path(base_dir)
        self.hot_cache_max_size = hot_cache_max_size or spec.hot_cache_max_size
        self.paged_ssd_cache_max_size = paged_ssd_cache_max_size or spec.paged_ssd_cache_max_size
        self.max_concurrent_requests = max_concurrent_requests or spec.max_concurrent_requests
        self.omlx_cli = Path(omlx_cli)
        self.log_level = log_level
        self.health_timeout_s = health_timeout_s
        self.load_timeout_s = load_timeout_s
        self.extra_args = list(extra_args or [])
        self.proc: subprocess.Popen[bytes] | None = None
        self._stdout_fh: Any = None
        self._client: httpx.Client | None = None

    # -- paths ---------------------------------------------------------------
    @property
    def model_id(self) -> str:
        return self.spec.id

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def base_path(self) -> Path:
        return self.base_dir / "base"

    @property
    def models_dir(self) -> Path:
        return self.base_dir / "models"

    @property
    def ssd_cache_dir(self) -> Path:
        return self.base_dir / "ssd-cache"

    @property
    def log_path(self) -> Path:
        return self.base_path / "logs" / "server.log"

    @property
    def stdout_path(self) -> Path:
        return self.base_dir / "omlx-stdout.log"

    # -- config --------------------------------------------------------------
    def prepare(self) -> None:
        """Write the isolated model dir symlink + settings files."""
        model_src = self.spec.resolved_model_path()
        if not model_src.exists():
            raise OMLXServerError(f"model path does not exist: {model_src}")
        self.models_dir.mkdir(parents=True, exist_ok=True)
        (self.base_path / "logs").mkdir(parents=True, exist_ok=True)
        self.ssd_cache_dir.mkdir(parents=True, exist_ok=True)

        link = self.models_dir / self.spec.id
        if link.is_symlink() or link.exists():
            if link.is_symlink():
                link.unlink()
            else:
                raise OMLXServerError(f"refusing to replace non-symlink {link}")
        link.symlink_to(model_src, target_is_directory=True)

        (self.base_path / "model_settings.json").write_text(
            json.dumps(
                {"version": MODEL_SETTINGS_VERSION, "models": {self.spec.id: build_model_settings(self.spec)}},
                indent=2,
            )
            + "\n"
        )
        (self.base_path / "settings.json").write_text(
            json.dumps(
                build_global_settings(
                    base_path=self.base_path,
                    host=self.host,
                    port=self.port,
                    ssd_cache_dir=self.ssd_cache_dir,
                    hot_cache_max_size=self.hot_cache_max_size,
                    paged_ssd_cache_max_size=self.paged_ssd_cache_max_size,
                    hot_cache_write_through=self.spec.hot_cache_write_through,
                    max_concurrent_requests=self.max_concurrent_requests,
                    log_level=self.log_level,
                ),
                indent=2,
            )
            + "\n"
        )

    def build_command(self) -> list[str]:
        cmd = [
            str(self.omlx_cli),
            "serve",
            "--model-dir", str(self.models_dir),
            "--base-path", str(self.base_path),
            "--host", self.host,
            "--port", str(self.port),
            "--no-hf-cache",
            "--headless",
            "--memory-guard-gb", str(self.spec.memory_guard_gb),
            "--paged-ssd-cache-dir", str(self.ssd_cache_dir),
            "--paged-ssd-cache-max-size", self.paged_ssd_cache_max_size,
            "--hot-cache-max-size", self.hot_cache_max_size,
        ]
        if self.spec.hot_cache_write_through:
            cmd.append("--hot-cache-write-through")
        cmd += [
            "--max-concurrent-requests", str(self.max_concurrent_requests),
            "--log-level", self.log_level,
        ]
        return cmd + self.extra_args

    # -- lifecycle -----------------------------------------------------------
    def start(self, preload: bool = True) -> "OMLXServerManager":
        if self.proc is not None:
            raise OMLXServerError("server already started")
        if not self.omlx_cli.exists():
            raise OMLXServerError(f"oMLX CLI not found at {self.omlx_cli}")
        if not port_is_free(self.port, self.host):
            raise OMLXServerError(f"port {self.port} already in use")
        self.prepare()
        self._stdout_fh = open(self.stdout_path, "ab")
        env = dict(os.environ, OMLX_HEADLESS="1", OMLX_BASE_PATH=str(self.base_path))
        self.proc = subprocess.Popen(
            self.build_command(),
            stdout=self._stdout_fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            start_new_session=True,  # own process group → clean killpg
        )
        try:
            self.wait_healthy()
            if preload:
                self.load_model()
        except BaseException:
            self.stop()
            raise
        return self

    def wait_healthy(self, timeout_s: float | None = None) -> None:
        t0 = time.monotonic()
        deadline = t0 + (timeout_s or self.health_timeout_s)
        preload_deadline = t0 + max(timeout_s or self.health_timeout_s, self.load_timeout_s)
        last_err = ""
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                raise OMLXServerError(
                    f"oMLX exited with code {self.proc.returncode} during startup; see {self.stdout_path}"
                )
            try:
                r = httpx.get(f"{self.base_url}/health", timeout=2.0)
                if r.status_code == 200:
                    return
                if r.status_code == 503 and timeout_s is None:
                    # Server is up and preloading pinned weights into Metal; grant load_timeout_s.
                    deadline = max(deadline, preload_deadline)
                last_err = f"HTTP {r.status_code}"
            except httpx.HTTPError as exc:
                last_err = str(exc)
            time.sleep(0.5)
        raise OMLXServerError(f"oMLX not healthy after timeout: {last_err}")

    def load_model(self) -> dict[str, Any]:
        r = self.client.post(f"/v1/models/{self.model_id}/load", timeout=self.load_timeout_s)
        if r.status_code >= 400:
            raise OMLXServerError(f"model load failed: HTTP {r.status_code} {r.text[:500]}")
        return _json_or_empty(r)

    def stop(self, timeout_s: float = 30.0) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            for sig, wait_s in ((signal.SIGTERM, timeout_s), (signal.SIGKILL, 10.0)):
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    proc.wait(timeout=wait_s)
                    break
                except subprocess.TimeoutExpired:
                    continue
        if self._stdout_fh is not None:
            self._stdout_fh.close()
            self._stdout_fh = None
        deadline = time.monotonic() + 15.0
        while not port_is_free(self.port, self.host):
            if time.monotonic() > deadline:
                raise OMLXServerError(f"port {self.port} still bound after stop()")
            time.sleep(0.25)

    def __enter__(self) -> "OMLXServerManager":
        if self.proc is None:
            self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- HTTP API ------------------------------------------------------------
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(base_url=self.base_url, timeout=60.0)
        return self._client

    def _get(self, path: str, **kw: Any) -> dict[str, Any]:
        r = self.client.get(path, **kw)
        r.raise_for_status()
        return _json_or_empty(r)

    def _post(self, path: str, json_body: Any = None, **kw: Any) -> dict[str, Any]:
        r = self.client.post(path, json=json_body, **kw)
        r.raise_for_status()
        return _json_or_empty(r)

    def get_admin_stats(self) -> dict[str, Any]:
        return self._get("/admin/api/stats", params={"model": self.model_id})

    def get_admin_activity(self) -> dict[str, Any]:
        return self._get("/admin/api/activity")

    def clear_hot_cache(self) -> dict[str, Any]:
        return self._post("/admin/api/hot-cache/clear")

    def clear_ssd_cache(self) -> dict[str, Any]:
        return self._post("/admin/api/ssd-cache/clear")

    def probe_cache(self, messages: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
        return self._post("/admin/api/cache/probe", {"model_id": self.model_id, "messages": messages, **extra})

    # -- log -----------------------------------------------------------------
    def log_offset(self) -> int:
        try:
            return self.log_path.stat().st_size
        except FileNotFoundError:
            return 0

    def read_log_since(self, offset: int) -> str:
        try:
            with open(self.log_path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                # Daily rotation truncates server.log; restart from 0 if so.
                fh.seek(offset if offset <= size else 0)
                return fh.read().decode("utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def scan_log_since(self, offset: int) -> LogEvents:
        return parse_log_events(self.read_log_since(offset))


def _json_or_empty(r: httpx.Response) -> dict[str, Any]:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {"data": data}

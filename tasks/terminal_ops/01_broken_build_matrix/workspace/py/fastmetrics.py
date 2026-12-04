"""Python ctypes wrapper for libfastmetrics."""
from __future__ import annotations

import ctypes
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parent.parent


def _load_lib() -> ctypes.CDLL:
    # BUG: ignores FASTMETRICS_LIB, ignores sys.platform (.dylib vs .so), ignores profile subdir
    lib_path = ROOT / "build" / "libfastmetrics.so"
    lib = ctypes.CDLL(str(lib_path))
    # BUG: missing argtypes and restype for fm_sum, fm_mean, fm_percentile, fm_compute_stats
    return lib


_LIB = _load_lib()


def _to_c_array(values: Sequence[int]):
    arr_t = ctypes.c_int64 * len(values)
    return arr_t(*values), ctypes.c_size_t(len(values))


def sum_i64(values: Sequence[int]) -> int:
    arr, n = _to_c_array(values)
    return int(_LIB.fm_sum(arr, n))


def mean_i64(values: Sequence[int]) -> float:
    arr, n = _to_c_array(values)
    return float(_LIB.fm_mean(arr, n))


def percentile_i64(values: Sequence[int], pct: int) -> int:
    if not values:
        raise ValueError("empty values")
    arr, n = _to_c_array(values)
    out = ctypes.c_int64(0)
    rc = _LIB.fm_percentile(arr, n, int(pct), ctypes.byref(out))
    if rc != 0:
        raise ValueError("fm_percentile failed")
    return int(out.value)


def compute_stats(values: Sequence[int]) -> dict:
    if not values:
        raise ValueError("empty values")
    return {
        "count": len(values),
        "sum": sum_i64(values),
        "min": percentile_i64(values, 0),
        "max": percentile_i64(values, 100),
        "mean": mean_i64(values),
        "p50": percentile_i64(values, 50),
        "p95": percentile_i64(values, 95),
    }

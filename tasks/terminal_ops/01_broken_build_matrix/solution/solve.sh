#!/usr/bin/env bash
# Oracle: fix Makefile (profiles, Darwin dylib/rpath, ringbuf.c, python3),
# C bugs in src/metrics.c & src/ringbuf.c, ctypes ABI in py/fastmetrics.py,
# and portable matrix runner in ci/build_matrix.sh; then run ci/build_matrix.sh.
set -euo pipefail

cat > Makefile <<'MKEOF'
CC ?= cc
AR ?= ar
PYTHON ?= python3
PROFILE ?= debug

ifneq ($(filter-out debug release,$(PROFILE)),)
$(error unsupported PROFILE=$(PROFILE); expected debug or release)
endif

BUILD_DIR := build/$(PROFILE)
BASE_CFLAGS := -std=c11 -Wall -Wextra -Werror -fPIC -Iinclude
ifeq ($(PROFILE),debug)
CFLAGS := $(BASE_CFLAGS) -O0 -g
else
CFLAGS := $(BASE_CFLAGS) -O2 -DNDEBUG
endif

UNAME_S := $(shell uname -s)
ifeq ($(UNAME_S),Darwin)
SHLIB_EXT := dylib
SHLIB_FLAGS := -dynamiclib -install_name @rpath/libfastmetrics.dylib
RPATH_FLAG := -Wl,-rpath,@loader_path
else
SHLIB_EXT := so
SHLIB_FLAGS := -shared -Wl,-soname,libfastmetrics.so
RPATH_FLAG := -Wl,-rpath,'$$ORIGIN'
endif

SRCS := src/metrics.c src/ringbuf.c
OBJS := $(patsubst src/%.c,$(BUILD_DIR)/%.o,$(SRCS))

STATIC_LIB := $(BUILD_DIR)/libfastmetrics.a
SHLIB := $(BUILD_DIR)/libfastmetrics.$(SHLIB_EXT)
CLI_BIN := $(BUILD_DIR)/fastmetrics
TEST_BIN := $(BUILD_DIR)/test_metrics

.PHONY: all test clean

all: $(STATIC_LIB) $(SHLIB) $(CLI_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/%.o: src/%.c include/metrics.h | $(BUILD_DIR)
	$(CC) $(CFLAGS) -c $< -o $@

$(STATIC_LIB): $(OBJS)
	$(AR) rcs $@ $^

$(SHLIB): $(OBJS)
	$(CC) $(SHLIB_FLAGS) $^ -o $@

$(CLI_BIN): src/cli.c $(SHLIB) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $< $(SHLIB) $(RPATH_FLAG) -o $@

$(TEST_BIN): c_tests/test_metrics.c $(STATIC_LIB) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $< $(STATIC_LIB) -o $@

test: all $(TEST_BIN)
	./$(TEST_BIN)
	FASTMETRICS_LIB="$(CURDIR)/$(SHLIB)" $(PYTHON) checks/test_fastmetrics.py

clean:
ifeq ($(origin PROFILE),command line)
	rm -rf $(BUILD_DIR)
else
	rm -rf build
endif
MKEOF

cat > src/metrics.c <<'CEOF'
#include "metrics.h"

#include <stdlib.h>
#include <string.h>

static int cmp_i64(const void *a, const void *b) {
    int64_t va = *(const int64_t *)a;
    int64_t vb = *(const int64_t *)b;
    return (va > vb) - (va < vb);
}

int64_t fm_sum(const int64_t *vals, size_t n) {
    if (!vals || n == 0) {
        return 0;
    }
    int64_t acc = 0;
    for (size_t i = 0; i < n; i++) {
        acc += vals[i];
    }
    return acc;
}

double fm_mean(const int64_t *vals, size_t n) {
    if (!vals || n == 0) {
        return 0.0;
    }
    long double acc = 0.0L;
    for (size_t i = 0; i < n; i++) {
        acc += (long double)vals[i];
    }
    return (double)(acc / (long double)n);
}

int fm_percentile(const int64_t *vals, size_t n, int pct, int64_t *out) {
    if (!vals || !out || n == 0 || pct < 0 || pct > 100) {
        return -1;
    }
    int64_t *copy = (int64_t *)malloc(n * sizeof(int64_t));
    if (!copy) {
        return -1;
    }
    memcpy(copy, vals, n * sizeof(int64_t));
    qsort(copy, n, sizeof(int64_t), cmp_i64);
    size_t idx = 0;
    if (pct > 0) {
        size_t k = ((size_t)pct * n + 99) / 100;
        idx = k > 0 ? k - 1 : 0;
        if (idx >= n) {
            idx = n - 1;
        }
    }
    *out = copy[idx];
    free(copy);
    return 0;
}

int fm_compute_stats(const int64_t *vals, size_t n, fm_stats_t *out) {
    if (!vals || !out || n == 0) {
        return -1;
    }
    out->count = n;
    out->sum = fm_sum(vals, n);
    out->mean = fm_mean(vals, n);
    if (fm_percentile(vals, n, 0, &out->min) != 0) return -1;
    if (fm_percentile(vals, n, 100, &out->max) != 0) return -1;
    if (fm_percentile(vals, n, 50, &out->p50) != 0) return -1;
    if (fm_percentile(vals, n, 95, &out->p95) != 0) return -1;
    return 0;
}
CEOF

cat > src/ringbuf.c <<'CEOF'
#include "metrics.h"

#include <stdlib.h>

int fm_ringbuf_init(fm_ringbuf_t *rb, size_t cap) {
    if (!rb || cap == 0) {
        return -1;
    }
    rb->data = (int64_t *)calloc(cap, sizeof(int64_t));
    if (!rb->data) {
        return -1;
    }
    rb->cap = cap;
    rb->head = 0;
    rb->len = 0;
    return 0;
}

void fm_ringbuf_free(fm_ringbuf_t *rb) {
    if (!rb) {
        return;
    }
    free(rb->data);
    rb->data = NULL;
    rb->cap = 0;
    rb->head = 0;
    rb->len = 0;
}

int fm_ringbuf_push(fm_ringbuf_t *rb, int64_t val) {
    if (!rb || !rb->data || rb->cap == 0) {
        return -1;
    }
    rb->data[rb->head] = val;
    rb->head = (rb->head + 1) % rb->cap;
    if (rb->len < rb->cap) {
        rb->len++;
    }
    return 0;
}

size_t fm_ringbuf_snapshot(const fm_ringbuf_t *rb, int64_t *out, size_t max_out) {
    if (!rb || !rb->data || !out || max_out == 0 || rb->len == 0) {
        return 0;
    }
    size_t count = rb->len < max_out ? rb->len : max_out;
    size_t start = (rb->head + rb->cap - rb->len) % rb->cap;
    for (size_t i = 0; i < count; i++) {
        out[i] = rb->data[(start + i) % rb->cap];
    }
    return count;
}
CEOF

cat > py/fastmetrics.py <<'PYEOF'
"""Python ctypes wrapper for libfastmetrics."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parent.parent


class _Stats(ctypes.Structure):
    _fields_ = [
        ("count", ctypes.c_size_t),
        ("sum", ctypes.c_int64),
        ("min", ctypes.c_int64),
        ("max", ctypes.c_int64),
        ("mean", ctypes.c_double),
        ("p50", ctypes.c_int64),
        ("p95", ctypes.c_int64),
    ]


def _default_lib_path() -> Path:
    ext = "dylib" if sys.platform == "darwin" else "so"
    profile = os.environ.get("FASTMETRICS_PROFILE", "debug")
    return ROOT / "build" / profile / f"libfastmetrics.{ext}"


def _load_lib() -> ctypes.CDLL:
    env_path = os.environ.get("FASTMETRICS_LIB")
    lib_path = Path(env_path) if env_path else _default_lib_path()
    lib = ctypes.CDLL(str(lib_path))

    lib.fm_sum.argtypes = [ctypes.POINTER(ctypes.c_int64), ctypes.c_size_t]
    lib.fm_sum.restype = ctypes.c_int64

    lib.fm_mean.argtypes = [ctypes.POINTER(ctypes.c_int64), ctypes.c_size_t]
    lib.fm_mean.restype = ctypes.c_double

    lib.fm_percentile.argtypes = [
        ctypes.POINTER(ctypes.c_int64),
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int64),
    ]
    lib.fm_percentile.restype = ctypes.c_int

    lib.fm_compute_stats.argtypes = [
        ctypes.POINTER(ctypes.c_int64),
        ctypes.c_size_t,
        ctypes.POINTER(_Stats),
    ]
    lib.fm_compute_stats.restype = ctypes.c_int
    return lib


_LIB = _load_lib()


def _to_c_array(values: Sequence[int]):
    arr_t = ctypes.c_int64 * len(values)
    return arr_t(*values), ctypes.c_size_t(len(values))


def sum_i64(values: Sequence[int]) -> int:
    if not values:
        return 0
    arr, n = _to_c_array(values)
    return int(_LIB.fm_sum(arr, n))


def mean_i64(values: Sequence[int]) -> float:
    if not values:
        return 0.0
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
    arr, n = _to_c_array(values)
    st = _Stats()
    if _LIB.fm_compute_stats(arr, n, ctypes.byref(st)) != 0:
        raise ValueError("fm_compute_stats failed")
    return {
        "count": int(st.count),
        "sum": int(st.sum),
        "min": int(st.min),
        "max": int(st.max),
        "mean": float(st.mean),
        "p50": int(st.p50),
        "p95": int(st.p95),
    }
PYEOF

cat > ci/build_matrix.sh <<'SHEOF'
#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${M5BENCH_PYTHON:-$(command -v python3.12 || command -v python3)}"
UNAME_S="$(uname -s)"
PLATFORM="$(printf '%s' "$UNAME_S" | tr '[:upper:]' '[:lower:]')"
if [ "$UNAME_S" = "Darwin" ]; then
  SHLIB_EXT="dylib"
else
  SHLIB_EXT="so"
fi

mkdir -p dist

"$PY" - "$PY" "$PLATFORM" "$SHLIB_EXT" <<'PYEOF'
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

py_exe, platform_name, shlib_ext = sys.argv[1], sys.argv[2], sys.argv[3]
root = Path.cwd()
expected = json.loads((root / "fixtures" / "expected_sample.json").read_text(encoding="utf-8"))

profiles_report = {}
all_passed = True

def artifact_info(rel: str) -> dict:
    p = root / rel
    data = p.read_bytes()
    return {
        "path": rel,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }

for profile in ("debug", "release"):
    bdir = f"build/{profile}"
    make_build = subprocess.run(["make", f"PROFILE={profile}", f"PYTHON={py_exe}", "all"], check=False)
    c_ok = False
    py_ok = False
    cli_ok = False

    if make_build.returncode == 0:
        c_res = subprocess.run([f"./{bdir}/test_metrics"] if False else ["make", f"PROFILE={profile}", f"PYTHON={py_exe}", f"{bdir}/test_metrics"], check=False)
        if c_res.returncode == 0:
            c_run = subprocess.run([f"./{bdir}/test_metrics"], check=False)
            c_ok = c_run.returncode == 0

        env = dict(os.environ)
        env["FASTMETRICS_LIB"] = str((root / bdir / f"libfastmetrics.{shlib_ext}").resolve())
        py_run = subprocess.run([py_exe, "checks/test_fastmetrics.py"], env=env, check=False)
        py_ok = py_run.returncode == 0

        cli_run = subprocess.run(
            [f"./{bdir}/fastmetrics", "fixtures/sample.dat"],
            capture_output=True,
            text=True,
            check=False,
        )
        if cli_run.returncode == 0:
            try:
                got = json.loads(cli_run.stdout)
                cli_ok = (
                    got.get("count") == expected["count"]
                    and got.get("sum") == expected["sum"]
                    and got.get("min") == expected["min"]
                    and got.get("max") == expected["max"]
                    and got.get("p50") == expected["p50"]
                    and got.get("p95") == expected["p95"]
                    and abs(float(got.get("mean", -1)) - float(expected["mean"])) <= 1e-6
                )
            except (ValueError, TypeError):
                cli_ok = False

    static_rel = f"{bdir}/libfastmetrics.a"
    shared_rel = f"{bdir}/libfastmetrics.{shlib_ext}"
    cli_rel = f"{bdir}/fastmetrics"
    artifacts = {}
    for key, rel in (("static_lib", static_rel), ("shared_lib", shared_rel), ("cli", cli_rel)):
        if (root / rel).is_file():
            artifacts[key] = artifact_info(rel)

    cell_ok = c_ok and py_ok and cli_ok and len(artifacts) == 3
    if not cell_ok:
        all_passed = False

    profiles_report[profile] = {
        "c_test_pass": c_ok,
        "py_test_pass": py_ok,
        "cli_pass": cli_ok,
        "artifacts": artifacts,
    }

report = {
    "platform": platform_name,
    "profiles": profiles_report,
    "all_passed": all_passed,
}
(root / "dist" / "matrix_report.json").write_text(
    json.dumps(report, indent=2) + "\n", encoding="utf-8"
)
sys.exit(0 if all_passed else 1)
PYEOF
SHEOF

chmod +x ci/build_matrix.sh
bash ci/build_matrix.sh

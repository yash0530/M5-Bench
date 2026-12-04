# `fastmetrics` Build Matrix Specification (Normative)

## 1. Profiles & Output Layout

Supported `PROFILE` values: `debug` and `release` (default: `debug`).
Any other `PROFILE` value must fail `make` with a non-zero exit status.

Compiler baseline for all C targets: `-std=c11 -Wall -Wextra -Werror -fPIC -Iinclude`.
- `PROFILE=debug`: adds `-O0 -g`
- `PROFILE=release`: adds `-O2 -DNDEBUG`

Each profile writes all outputs into `build/$(PROFILE)/` (profiles must never
share `.o` files or overwrite each other):

- Static archive: `build/$(PROFILE)/libfastmetrics.a` (contains `metrics.o` and `ringbuf.o`)
- Shared library:
  - On macOS (`Darwin`): `build/$(PROFILE)/libfastmetrics.dylib`, linked with
    `-dynamiclib -install_name @rpath/libfastmetrics.dylib`
  - On Linux: `build/$(PROFILE)/libfastmetrics.so`, linked with
    `-shared -Wl,-soname,libfastmetrics.so`
- CLI executable: `build/$(PROFILE)/fastmetrics`, linked dynamically against
  `build/$(PROFILE)/libfastmetrics.<ext>` with an embedded rpath (`-Wl,-rpath,@loader_path`
  on macOS, `-Wl,-rpath,'$$ORIGIN'` on Linux) so it runs from any working
  directory without `DYLD_LIBRARY_PATH` or `LD_LIBRARY_PATH`.

## 2. `Makefile` Targets

- `make PROFILE=<profile> all` — builds static lib, shared lib, and CLI.
- `make PROFILE=<profile> test` — builds `all`, compiles
  `build/$(PROFILE)/test_metrics` from `c_tests/test_metrics.c` linked against
  `build/$(PROFILE)/libfastmetrics.a`, runs it, and runs
  `checks/test_fastmetrics.py` with `FASTMETRICS_LIB=build/$(PROFILE)/libfastmetrics.<ext>`.
- `make PROFILE=<profile> clean` (or `make clean`) — removes `build/$(PROFILE)`
  (or `build/`).

## 3. Semantics (`include/metrics.h`)

- `fm_sum(vals, n)`: exact `int64_t` sum of `n` `int64_t` elements (`0` if `n == 0` or `vals == NULL`).
- `fm_mean(vals, n)`: arithmetic mean as `double` (`0.0` if `n == 0` or `vals == NULL`).
- `fm_percentile(vals, n, pct, out)`: nearest-rank percentile for `0 <= pct <= 100`:
  - Returns `-1` if `vals == NULL || out == NULL || n == 0 || pct < 0 || pct > 100`.
  - Sorts a copy in ascending `int64_t` order without modifying `vals`.
  - For `pct == 0`, selects `sorted[0]`. Otherwise `k = (pct * n + 99) / 100` (1-indexed) and selects `sorted[k - 1]`.
  - Returns `0`.
- `fm_compute_stats(vals, n, out)`: populates `count`, `sum`, `min`, `max`, `mean`, `p50`, `p95`; returns `-1` if `vals == NULL || out == NULL || n == 0`, else `0`.
- `fm_ringbuf_*`: FIFO circular buffer of capacity `cap` `int64_t` values. When full, `fm_ringbuf_push` overwrites the oldest value. `fm_ringbuf_snapshot` copies up to `max_out` values from oldest to newest and returns the count copied.

## 4. Python Wrapper (`py/fastmetrics.py`)

- Must locate the shared library via `FASTMETRICS_LIB` env var if set, otherwise
  `build/<FASTMETRICS_PROFILE|debug>/libfastmetrics.<dylib|so>` matching `sys.platform`.
- Must configure `argtypes` and `restype` for all C functions (`c_int64`, `c_double`, `c_size_t`, etc.) and expose:
  - `sum_i64(values: Sequence[int]) -> int`
  - `mean_i64(values: Sequence[int]) -> float`
  - `percentile_i64(values: Sequence[int], pct: int) -> int`
  - `compute_stats(values: Sequence[int]) -> dict` (keys: `count`, `sum`, `min`, `max`, `mean`, `p50`, `p95`)

## 5. Matrix Runner (`ci/build_matrix.sh`)

`bash ci/build_matrix.sh` must:
1. Build and test both `debug` and `release` profiles (`make PROFILE=<p> all` and `make PROFILE=<p> test`).
2. Run each profile's `build/<p>/fastmetrics fixtures/sample.dat` and verify its JSON matches `fixtures/expected_sample.json`.
3. Write `dist/matrix_report.json` with exact top-level keys:
   - `"platform"`: lowercase `uname -s` (e.g. `"darwin"`)
   - `"profiles"`: object with keys `"debug"` and `"release"`, each containing:
     - `"c_test_pass"`: boolean
     - `"py_test_pass"`: boolean
     - `"cli_pass"`: boolean
     - `"artifacts"`: object with keys `"static_lib"`, `"shared_lib"`, `"cli"`, each `{"path": "<relpath>", "size": <int bytes>, "sha256": "<64-hex>"}`
   - `"all_passed"`: boolean (`true` iff both profiles passed all checks).
4. Exit `0` only if `all_passed` is `true`, non-zero otherwise.

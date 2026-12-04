#include "metrics.h"

#include <stdlib.h>
#include <string.h>

static int cmp_i64(const void *a, const void *b) {
    /* BUG: overflows when |*a - *b| > INT_MAX and truncates int64_t -> int */
    return (int)(*(const int64_t *)a - *(const int64_t *)b);
}

int64_t fm_sum(const int64_t *vals, size_t n) {
    if (!vals || n == 0) {
        return 0;
    }
    /* BUG: 32-bit accumulator overflows on int64_t inputs */
    int32_t acc = 0;
    for (size_t i = 0; i < n; i++) {
        acc += (int32_t)vals[i];
    }
    return (int64_t)acc;
}

double fm_mean(const int64_t *vals, size_t n) {
    if (!vals || n == 0) {
        return 0.0;
    }
    return (double)fm_sum(vals, n) / (double)n;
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
    /* BUG: wrong percentile indexing (0-based floor instead of nearest-rank) */
    size_t idx = ((size_t)pct * n) / 100;
    if (idx >= n) {
        idx = n - 1;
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

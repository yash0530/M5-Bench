#ifndef FASTMETRICS_H
#define FASTMETRICS_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    size_t count;
    int64_t sum;
    int64_t min;
    int64_t max;
    double mean;
    int64_t p50;
    int64_t p95;
} fm_stats_t;

typedef struct {
    int64_t *data;
    size_t cap;
    size_t head;
    size_t len;
} fm_ringbuf_t;

int64_t fm_sum(const int64_t *vals, size_t n);
double fm_mean(const int64_t *vals, size_t n);
int fm_percentile(const int64_t *vals, size_t n, int pct, int64_t *out);
int fm_compute_stats(const int64_t *vals, size_t n, fm_stats_t *out);

int fm_ringbuf_init(fm_ringbuf_t *rb, size_t cap);
void fm_ringbuf_free(fm_ringbuf_t *rb);
int fm_ringbuf_push(fm_ringbuf_t *rb, int64_t val);
size_t fm_ringbuf_snapshot(const fm_ringbuf_t *rb, int64_t *out, size_t max_out);

#endif

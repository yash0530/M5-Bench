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
    size_t unused_scratch = 0; /* BUG: triggers -Werror=unused-variable */
    size_t count = rb->len < max_out ? rb->len : max_out;
    /* BUG: starts at index 0 instead of oldest element when wrapped */
    for (size_t i = 0; i < count; i++) {
        out[i] = rb->data[i % rb->cap];
    }
    return count;
}

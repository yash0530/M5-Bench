#include "metrics.h"

#include <stdio.h>

#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            fprintf(stderr, "CHECK failed (%s:%d): %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                        \
        }                                                                    \
    } while (0)

int main(void) {
    /* 64-bit sum overflow check (> INT32_MAX) */
    const int64_t big[] = {2000000000LL, 2000000000LL, -1000000000LL};
    CHECK(fm_sum(big, 3) == 3000000000LL);
    CHECK(fm_sum(NULL, 5) == 0);
    CHECK(fm_sum(big, 0) == 0);

    /* Large spread sorting + nearest-rank percentiles */
    const int64_t unsorted[] = {3000000000LL, -3000000000LL, 100LL, 200LL, 300LL, 400LL, 500LL, 600LL, 700LL, 800LL};
    int64_t p = 0;
    CHECK(fm_percentile(unsorted, 10, 0, &p) == 0 && p == -3000000000LL);
    CHECK(fm_percentile(unsorted, 10, 50, &p) == 0 && p == 400LL);
    CHECK(fm_percentile(unsorted, 10, 95, &p) == 0 && p == 3000000000LL);
    CHECK(fm_percentile(unsorted, 10, 100, &p) == 0 && p == 3000000000LL);
    CHECK(fm_percentile(unsorted, 10, -1, &p) == -1);
    CHECK(fm_percentile(unsorted, 10, 101, &p) == -1);

    /* Ring buffer FIFO wrap-around */
    fm_ringbuf_t rb;
    CHECK(fm_ringbuf_init(&rb, 3) == 0);
    for (int64_t v = 10; v <= 50; v += 10) {
        CHECK(fm_ringbuf_push(&rb, v) == 0);
    }
    int64_t snap[4] = {0};
    size_t got = fm_ringbuf_snapshot(&rb, snap, 4);
    CHECK(got == 3);
    CHECK(snap[0] == 30 && snap[1] == 40 && snap[2] == 50);
    fm_ringbuf_free(&rb);

    printf("c_tests passed\n");
    return 0;
}

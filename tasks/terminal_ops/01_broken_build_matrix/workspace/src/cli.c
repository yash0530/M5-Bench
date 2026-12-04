#include "metrics.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int read_values(FILE *fp, int64_t **out_vals, size_t *out_n) {
    size_t cap = 64;
    size_t n = 0;
    int64_t *vals = (int64_t *)malloc(cap * sizeof(int64_t));
    if (!vals) {
        return -1;
    }
    char buf[256];
    while (fgets(buf, sizeof(buf), fp) != NULL) {
        char *p = buf;
        while (*p == ' ' || *p == '\t') {
            p++;
        }
        if (*p == '\n' || *p == '\r' || *p == '\0' || *p == '#') {
            continue;
        }
        errno = 0;
        char *end = NULL;
        long long v = strtoll(p, &end, 10);
        if (errno != 0 || end == p) {
            free(vals);
            return -1;
        }
        while (*end == ' ' || *end == '\t' || *end == '\r' || *end == '\n') {
            end++;
        }
        if (*end != '\0') {
            free(vals);
            return -1;
        }
        if (n == cap) {
            cap *= 2;
            int64_t *grown = (int64_t *)realloc(vals, cap * sizeof(int64_t));
            if (!grown) {
                free(vals);
                return -1;
            }
            vals = grown;
        }
        vals[n++] = (int64_t)v;
    }
    *out_vals = vals;
    *out_n = n;
    return 0;
}

int main(int argc, char **argv) {
    FILE *fp = stdin;
    if (argc > 1 && strcmp(argv[1], "-") != 0) {
        fp = fopen(argv[1], "r");
        if (!fp) {
            fprintf(stderr, "failed to open %s\n", argv[1]);
            return 2;
        }
    }
    int64_t *vals = NULL;
    size_t n = 0;
    if (read_values(fp, &vals, &n) != 0) {
        if (fp != stdin) fclose(fp);
        fprintf(stderr, "invalid input\n");
        return 1;
    }
    if (fp != stdin) {
        fclose(fp);
    }
    fm_stats_t st;
    if (fm_compute_stats(vals, n, &st) != 0) {
        free(vals);
        fprintf(stderr, "empty input\n");
        return 1;
    }
    printf(
        "{\"count\":%zu,\"sum\":%" PRId64 ",\"min\":%" PRId64 ",\"max\":%" PRId64
        ",\"mean\":%.6f,\"p50\":%" PRId64 ",\"p95\":%" PRId64 "}\n",
        st.count, st.sum, st.min, st.max, st.mean, st.p50, st.p95);
    free(vals);
    return 0;
}

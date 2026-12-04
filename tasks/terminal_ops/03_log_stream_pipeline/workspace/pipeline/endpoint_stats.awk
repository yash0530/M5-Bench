# Input (sorted by endpoint, then latency asc): endpoint \t status \t latency_ms \t ip
# Output: endpoint \t count \t errors \t error_rate \t p50_ms \t p95_ms

function flush(   p50, p95) {
  if (n == 0) return
  p50 = lat[int(n * 0.50)]
  p95 = lat[int(n * 0.95)]
  if (p50 == "") p50 = lat[1]
  if (p95 == "") p95 = lat[1]
  printf "%s\t%d\t%d\t%.4f\t%d\t%d\n", key, n, errs, errs / n, p50, p95
}

$1 != key {
  flush()
  key = $1; n = 0; errs = 0
  delete lat
}

{
  n++
  lat[n] = $3
  if ($2 >= 500) errs++
}

END { flush() }

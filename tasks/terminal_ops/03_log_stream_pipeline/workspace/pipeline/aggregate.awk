# Parses one access log into tagged TSV records for run.sh.
#   R <TAB> "METHOD path" <TAB> status <TAB> latency_ms <TAB> ip
#   M                                    (malformed line)
# Field layout: ts ip method path status bytes latency_ms

/^#/      { next }
NF == 0   { next }
NF != 7 && NF != 8 { print "M"; next }

{
  ts = $1; ip = $2; method = $3; path = $4; status = $5; lat = $7

  if (status !~ /^[1-5][0-9][0-9]$/) { print "M"; next }
  if (method !~ /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)$/) { print "M"; next }

  # normalise ids so /api/users/1 and /api/users/2 roll up together
  sub(/\?.*$/, "", path)
  gsub(/[0-9]+/, ":id", path)

  printf "R\t%s %s\t%s\t%d\t%s\n", method, path, status, lat, ip
}

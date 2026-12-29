#!/bin/sh
# Rebuild the expected results with Node 26.15.0.
cd "$(dirname "$0")" || exit 1
node edges.js > edges.txt || exit 1
for name in sync stream zstd; do
  cat harness.js "$name.js" | node > "$name.json" || exit 1
done

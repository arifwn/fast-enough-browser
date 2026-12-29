#!/bin/sh
# Rewrite the expected outputs with Node 26.15.0.
cd "$(dirname "$0")" || exit 1
for name in readable writable pipe bridges; do
  if [ -f "$name.js" ]; then
    cat harness.js "$name.js" | node - > "$name.json"
  fi
done

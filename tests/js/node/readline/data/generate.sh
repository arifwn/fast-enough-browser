#!/bin/sh
# Rebuild the expected results with Node 26.15.0.
cd "$(dirname "$0")" || exit 1
for name in basic cursor keys; do
  node "$name.js" > "$name.txt" || exit 1
done
python3 drive.py "$(command -v node)" > terminal_expected.json

#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
output="${1:-$root/.fixture-lens/demo}"
mkdir -p "$output"
database="$output/history.sqlite3"
for revision in stable candidate; do
  for execution in a b; do
    fixture-lens --db "$database" --scope synthetic ingest \
      --run-id "$revision-$execution" --revision "$revision" \
      "$root/tests/fixtures/$revision-$execution.xml"
  done
done

fixture-lens --db "$database" --scope synthetic analyze --revision stable \
  --output "$output/analysis.json"
fixture-lens --db "$database" --scope synthetic compare --baseline stable --candidate candidate \
  --output "$output/comparison.json"
fixture-lens --db "$database" --scope synthetic compare --baseline stable --candidate candidate \
  --format html --output "$output/comparison.html"
printf 'Demo reports written to %s\n' "$output"

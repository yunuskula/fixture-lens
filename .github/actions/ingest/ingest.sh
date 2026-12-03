#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$LENS_ACTION_PATH/../../../src"
export PYTHONSAFEPATH=1
# Prefix relative paths so a directory beginning with '-' is still an operand.
reports="$LENS_REPORTS"
if [[ "$reports" != /* ]]; then
  reports="./$reports"
fi

list="$(mktemp)"
trap 'rm -f -- "$list"' EXIT
find "$reports" -type f -name '*.xml' -print0 | LC_ALL=C sort -z > "$list"
mapfile -d '' -t shards < "$list"
if (("${#shards[@]}" == 0)); then
  printf '%s\n' 'No XML reports found in the input directory.' >&2
  exit 2
fi
python -m fixture_lens --db "$LENS_DB" --scope "$LENS_SCOPE" ingest \
  --run-id="$LENS_RUN_ID" --revision="$LENS_REVISION" -- "${shards[@]}"

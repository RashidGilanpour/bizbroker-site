#!/usr/bin/env bash
# Builds market-map/data/fsq/{STATE}.json.gz from the latest Foursquare OS Places release.
# Env: HF_TOKEN (required), STATES (optional, e.g. "CA,TX"; blank = every state).
# Local test without Hugging Face: PARQUET_GLOB=/path/*.parquet RELEASE=test bash build-fsq.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

OUT=market-map/data/fsq
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
umask 077

if [[ -z "${PARQUET_GLOB:-}" ]]; then
  : "${HF_TOKEN:?HF_TOKEN is empty. Add the repo secret HF_TOKEN_MARKET_MAP.}"
  RELEASE=$(curl -fsS -H "Authorization: Bearer $HF_TOKEN" \
      "https://huggingface.co/api/datasets/foursquare/fsq-os-places/tree/main/release" \
    | jq -r '.[].path' | sed -n 's|^release/dt=||p' | sort | tail -1)
  [[ -n "$RELEASE" ]] || { echo "No release found. Has Hugging Face granted access to foursquare/fsq-os-places?"; exit 1; }
  PARQUET_GLOB="hf://datasets/foursquare/fsq-os-places/release/dt=$RELEASE/places/parquet/*.parquet"
fi
RELEASE=${RELEASE:-unknown}
echo "Foursquare release: $RELEASE"

STATE_FILTER=""
if [[ -n "${STATES:-}" ]]; then
  list=$(echo "$STATES" | tr '[:lower:]' '[:upper:]' | tr -cd 'A-Z,' | sed "s/,/','/g")
  STATE_FILTER="AND region IN ('$list')"
  echo "States: $STATES"
fi

SQL="$WORK/build.sql"
{
  echo "INSTALL httpfs; LOAD httpfs;"
  echo "SET temp_directory='$WORK/tmp'; SET preserve_insertion_order=false;"
  if [[ -n "${HF_TOKEN:-}" ]]; then
    printf "CREATE SECRET hf (TYPE huggingface, TOKEN '%s');\n" "$HF_TOKEN"
  fi
  sed -e "s|PARQUET_GLOB|$PARQUET_GLOB|" -e "s|-- STATE_FILTER|$STATE_FILTER|" .github/scripts/fsq-counts.sql
} > "$SQL"

DB="$WORK/fsq.duckdb"
duckdb "$DB" < "$SQL"
rm -f "$SQL"

mkdir -p "$OUT"
BUILT=$(date -u +%F)
for r in $(duckdb -noheader -list "$DB" "SELECT DISTINCT region FROM counts ORDER BY 1"); do
  [[ "$r" =~ ^[A-Z]{2}$ ]] || continue
  duckdb "$DB" "COPY (SELECT zip, cat, open, opened12, closed12 FROM counts WHERE region = '$r' ORDER BY zip, cat) TO '$WORK/$r.json' (FORMAT JSON, ARRAY true)"
  jq -c --arg rel "$RELEASE" --arg built "$BUILT" '{meta: {release: $rel, built: $built}, rows: .}' "$WORK/$r.json" \
    | gzip -9n > "$OUT/$r.json.gz"
  rm -f "$WORK/$r.json"
done
ls -la "$OUT"

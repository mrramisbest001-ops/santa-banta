#!/usr/bin/env bash
# GitHub Actions supervisor — no cache, no secrets, state file lives in the repo.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INTERVAL="${INTERVAL:-30}"
TARGET="${TARGET:-150}"
MAX_RUNTIME="${MAX_RUNTIME:-2400}"

TOTAL=0; SUCCESS=0; FAILED=0
START_TS=$(date +%s)

echo "=== Runner started at $(date) | INTERVAL=${INTERVAL}s | MAX_RUNTIME=${MAX_RUNTIME}s ==="

while true; do
    NOW=$(date +%s)
    if [ $((NOW - START_TS)) -ge "$MAX_RUNTIME" ]; then
        echo "Max runtime reached, exiting."
        break
    fi

    TOTAL=$((TOTAL + 1))
    OUTPUT=$(python3 "$SCRIPT_DIR/naturals_santa.py" all --target "$TARGET" 2>&1 < /dev/null)
    CODE=$?

    if [ "$CODE" -eq 0 ]; then SUCCESS=$((SUCCESS + 1)); RESULT="SUCCESS"
    else FAILED=$((FAILED + 1)); RESULT="FAILED"; fi

    echo "[$(date '+%H:%M:%S')] Run #${TOTAL} | ${RESULT} | Success: ${SUCCESS} | Failed: ${FAILED}"

    if printf '%s\n' "$OUTPUT" | grep -q "hourly_limit_reached"; then
        echo "=== Hourly limit reached — exiting for this hour. ==="
        break
    fi

    # If the token got popped (token_invalid), stop and let the workflow fail visibly
    if printf '%s\n' "$OUTPUT" | grep -qE "(no_token|token_invalid)"; then
        echo "=== Token invalid/missing — need to re-login and re-commit state file. ==="
        exit 1
    fi

    sleep "$INTERVAL"
done

echo "=== Done. Total: ${TOTAL} | Success: ${SUCCESS} | Failed: ${FAILED} ==="
exit 0

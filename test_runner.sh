#!/usr/bin/env bash
# GitHub Actions version of test_runner.sh
# Runs in a loop until hourly_limit_reached or max runtime, then exits 0.

set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INTERVAL="${INTERVAL:-30}"
TARGET="${TARGET:-150}"
MAX_RUNTIME="${MAX_RUNTIME:-2400}"   # 55 minutes max
TOTAL=0
SUCCESS=0
FAILED=0
START_TS=$(date +%s)

echo "=== GitHub Actions runner started at $(date) ==="

while true; do
    # Hard stop if we've been running too long
    NOW=$(date +%s)
    ELAPSED=$((NOW - START_TS))
    if [ "$ELAPSED" -ge "$MAX_RUNTIME" ]; then
        echo "Max runtime (${MAX_RUNTIME}s) reached, exiting cleanly."
        break
    fi

    TOTAL=$((TOTAL + 1))
    OUTPUT=$(python3 "$SCRIPT_DIR/naturals_santa.py" all --target "$TARGET" 2>&1 < /dev/null)
    CODE=$?

    if [ "$CODE" -eq 0 ]; then
        SUCCESS=$((SUCCESS + 1))
        RESULT="SUCCESS"
    else
        FAILED=$((FAILED + 1))
        RESULT="FAILED"
    fi

    # Print concise summary
    echo "[$(date '+%H:%M:%S')] Run #${TOTAL} | ${RESULT} | Success: ${SUCCESS} | Failed: ${FAILED}"

    # Stop if hourly limit hit — job done for this hour
    if printf '%s\n' "$OUTPUT" | grep -q "hourly_limit_reached"; then
        echo "=== Hourly limit reached, exiting for this hour. ==="
        break
    fi

    sleep "$INTERVAL"
done

echo "=== Done. Total: ${TOTAL} | Success: ${SUCCESS} | Failed: ${FAILED} ==="
exit 0

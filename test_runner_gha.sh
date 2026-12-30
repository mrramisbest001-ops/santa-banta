#!/usr/bin/env bash
# GitHub Actions supervisor — no cache, state file lives in the repo.
# Randomizes TARGET per play and sleep between plays to look human.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAX_RUNTIME="${MAX_RUNTIME:-2400}"   # 40 min safety ceiling

TOTAL=0; SUCCESS=0; FAILED=0
START_TS=$(date +%s)

echo "=== Runner started at $(date) | MAX_RUNTIME=${MAX_RUNTIME}s ==="

while true; do
    NOW=$(date +%s)
    if [ $((NOW - START_TS)) -ge "$MAX_RUNTIME" ]; then
        echo "Max runtime reached, exiting."
        break
    fi

    # Random target per play: 115-185 (bias range around the middle)
    TARGET=$((115 + RANDOM % 71))

    TOTAL=$((TOTAL + 1))
    OUTPUT=$(python3 "$SCRIPT_DIR/naturals_santa.py" all --target "$TARGET" 2>&1 < /dev/null)
    CODE=$?

    if [ "$CODE" -eq 0 ]; then
        SUCCESS=$((SUCCESS + 1)); RESULT="SUCCESS"
    else
        FAILED=$((FAILED + 1)); RESULT="FAILED"
    fi

    echo "[$(date '+%H:%M:%S')] Run #${TOTAL} (target=${TARGET}) | ${RESULT} | Success: ${SUCCESS} | Failed: ${FAILED}"

    # Stop immediately once the hour's 10 plays are consumed
    if printf '%s\n' "$OUTPUT" | grep -q "hourly_limit_reached"; then
        echo "=== Hourly limit reached — exiting for this hour. ==="
        break
    fi

    # If the token got popped (token_invalid) or missing (no_token), stop loudly
    if printf '%s\n' "$OUTPUT" | grep -qE "(no_token|token_invalid)"; then
        echo "=== Token invalid/missing — re-login locally and re-commit .naturals_state.json. ==="
        exit 1
    fi

    # Random sleep 45-89s between plays (human-like gap)
    sleep $((45 + RANDOM % 45))
done

echo "=== Done. Total: ${TOTAL} | Success: ${SUCCESS} | Failed: ${FAILED} ==="
exit 0

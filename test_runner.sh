
#!/usr/bin/env bash

# Quiet bot/test supervisor
# Usage:
#   ./test_runner.sh          # Run live bot (naturals_santa.py all --target 150)
#   ./test_runner.sh --mock   # Run isolated mock point generator

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INTERVAL="${INTERVAL:-60}"
TARGET="${TARGET:-150}"
MODE="live"
TOTAL=0
SUCCESS=0
FAILED=0
LOG="$SCRIPT_DIR/test_runner.log"

if [ "${1:-}" = "--mock" ]; then
    MODE="mock"
fi

trap 'echo; echo "Stopped. Total: $TOTAL | Success: $SUCCESS | Failed: $FAILED"; exit 0' INT TERM

echo "======================================"
if [ "$MODE" = "mock" ]; then
    echo "       TEST RUNNER STARTED (MOCK)"
else
    echo "       TEST RUNNER STARTED (LIVE)"
fi
echo "======================================"

while true; do
    TOTAL=$((TOTAL + 1))

    if [ "$MODE" = "mock" ]; then
        OUTPUT=$(python3 "$SCRIPT_DIR/naturals_santa_test.py" --points 5000 2>&1 < /dev/null)
        CODE=$?
    else
        OUTPUT=$(python3 "$SCRIPT_DIR/naturals_santa.py" all --target "$TARGET" 2>&1 < /dev/null)
        CODE=$?
    fi

    if [ "$CODE" -eq 0 ]; then
        SUCCESS=$((SUCCESS + 1))
        RESULT="SUCCESS"
    else
        FAILED=$((FAILED + 1))
        RESULT="FAILED"
    fi

    # Extract concise points/spins summary for terminal display
    if [ "$MODE" = "mock" ]; then
        INFO=$(printf '%s\n' "$OUTPUT" | sed -n 's/^balance[[:space:]]*:[[:space:]]*/Balance: /p' | head -n 1)
    else
        PTS_START=$(printf '%s\n' "$OUTPUT" | sed -n 's/^Points[[:space:]]*:[[:space:]]*//p' | head -n 1)
        PTS_NOW=$(printf '%s\n' "$OUTPUT" | sed -n 's/^Points now[[:space:]]*:[[:space:]]*//p' | head -n 1)
        SPINS_CNT=$(printf '%s\n' "$OUTPUT" | sed -n 's/^--- Pending spins\/scratch cards:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n 1)
        if [ -n "$PTS_START" ] && [ -n "$PTS_NOW" ]; then
            INFO="Points: ${PTS_START} -> ${PTS_NOW}"
        elif [ -n "$PTS_START" ]; then
            INFO="Points: ${PTS_START}"
        else
            INFO=""
        fi
        if [ -n "$SPINS_CNT" ]; then
            INFO="${INFO:+$INFO | }Spins: $SPINS_CNT"
        fi
    fi

    if [ "$CODE" -ne 0 ]; then
        ERR_LINE=$(printf '%s\n' "$OUTPUT" | grep -E '(API error:|Refusing:|✗|Error|Traceback)' | tail -n 1)
        if [ -n "$ERR_LINE" ]; then
            INFO="${INFO:+$INFO | }$ERR_LINE"
        fi
    fi

    # Keep only a short summary in terminal
    if [ -n "$INFO" ]; then
        printf '[%s] Run #%s | %s | %s | Success: %s | Failed: %s\n' \
            "$(date '+%H:%M:%S')" \
            "$TOTAL" "$RESULT" "$INFO" "$SUCCESS" "$FAILED"
    else
        printf '[%s] Run #%s | %s | Success: %s | Failed: %s\n' \
            "$(date '+%H:%M:%S')" \
            "$TOTAL" "$RESULT" "$SUCCESS" "$FAILED"
    fi

    # Full diagnostic output goes to log
    {
        echo "===== Run $TOTAL ($MODE) | $(date) ====="
        echo "$OUTPUT"
    } >> "$LOG"

    sleep "$INTERVAL"
done


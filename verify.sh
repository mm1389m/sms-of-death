set -euo pipefail

PY="${PY:-python3}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

"$PY" wap_push_payload.py
echo
"$PY" wap_push_payload.py --sweep
echo

javac -d . SodRepro.java
java -Xmx256m SodRepro
echo

"$PY" sms_deliver.py --dry-run --to +989121234567
echo

PORT=2779
"$PY" fake_smsc.py --port "$PORT" > /tmp/sod_smsc_$$.log 2>&1 &
SMSC_PID=$!
trap 'kill "$SMSC_PID" 2>/dev/null || true' EXIT
sleep 1
"$PY" smpp_send.py --host 127.0.0.1 --port "$PORT" \
    --system-id verify --password verify --to 989121234567
echo
cat /tmp/sod_smsc_$$.log
rm -f /tmp/sod_smsc_$$.log

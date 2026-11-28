#!/bin/sh
# Send one text message to the DingTalk robot. Reads NADOU_DINGTALK_WEBHOOK_URL and
# NADOU_DINGTALK_WEBHOOK_SECRET (加签) from the environment; never prints them.
set -eu
MSG="${1:-nadou alert}"
[ -n "${NADOU_DINGTALK_WEBHOOK_URL:-}" ] || { echo "webhook not set"; exit 0; }
TS="$(date +%s%3N)"
SIGN="$(printf '%s\n%s' "$TS" "$NADOU_DINGTALK_WEBHOOK_SECRET" \
  | openssl dgst -sha256 -hmac "$NADOU_DINGTALK_WEBHOOK_SECRET" -binary | base64 \
  | python3 -c 'import sys,urllib.parse;print(urllib.parse.quote_plus(sys.stdin.read().strip()))')"
curl -fsS -m 10 -H 'Content-Type: application/json' \
  -d "{\"msgtype\":\"text\",\"text\":{\"content\":\"[那豆在架] $(hostname): $MSG\"}}" \
  "${NADOU_DINGTALK_WEBHOOK_URL}&timestamp=${TS}&sign=${SIGN}" > /dev/null

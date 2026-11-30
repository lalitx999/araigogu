#!/usr/bin/env bash
# End-to-end smoke test against a RUNNING stack (default http://localhost:8000).
#   scripts/smoke.sh [BASE_URL] [AI_URL]
# Needs: bash, curl, python3. Creates a throw-away user; safe to re-run.
set -u
BASE="${1:-http://localhost:8000}"
AI="${2:-http://localhost:8001}"
JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT
EMAIL="smoke$(date +%s)@example.com"; PW="Smoke-test-pass-9731"
pass=0; fail=0
ok()  { echo "  ok   $1"; pass=$((pass+1)); }
bad() { echo "  FAIL $1  ($2)"; fail=$((fail+1)); }
check() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "got '$2', want '$3'"; fi; }
json() { python3 -c "import sys,json
try: d=json.load(sys.stdin); v=d
except Exception: print('<not-json>'); sys.exit()
for k in sys.argv[1].split('.'):
    v=v.get(k,'<missing>') if isinstance(v,dict) else '<missing>'
print(v)" "$1"; }
present() { case "$1" in ""|"<missing>"|"<not-json>") return 1;; *) return 0;; esac; }
csrf() { awk '$6=="csrftoken"{print $7}' "$JAR" | tail -1; }
post() { # post URL [curl args...]  -> body; ajax headers + csrf
  local url="$1"; shift
  curl -s -X POST -b "$JAR" -c "$JAR" -H "X-Requested-With: XMLHttpRequest" -H "X-CSRFToken: $(csrf)" -H "Referer: $BASE/" "$@" "$url"; }

echo "== services"
check "web /healthz"        "$(curl -s "$BASE/healthz" | json status)" ok
check "ai-service /health"  "$(curl -s -o /dev/null -w '%{http_code}' "$AI/health")" 200
echo "   ai status: $(curl -s "$AI/health" | json status)  (no_providers => degraded mode, AI-dependent steps are expected to differ)"
RID="$(curl -sI "$BASE/" | tr -d '\r' | awk -F': ' 'tolower($1)=="x-request-id"{print $2}')"
present "$RID" && ok "X-Request-ID on responses" || bad "X-Request-ID" "missing"

echo "== no-CDN guarantees"
H="$(curl -sI "$BASE/")"
echo "$H" | grep -qi "content-security-policy: default-src 'self'" && ok "CSP header present" || bad "CSP header" "missing"
HTML="$(curl -s "$BASE/")"
if [ -z "$HTML" ]; then bad "home page" "empty response"
# canonical/og links point at this site itself; tipme.in.th is the one allowed donation hyperlink
elif EXT="$(echo "$HTML" | grep -oE '(src|href|content)="(https?:)?//[^"]*"' | grep -vF "$BASE" | grep -v 'tipme\.in\.th')"; then
  bad "external URL in page" "$(echo "$EXT" | head -1)"
else ok "page references no external host"; fi
check "bootstrap css served"  "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/static/vendor/bootstrap/css/bootstrap.min.css")" 200
check "bootstrap js served"   "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/static/vendor/bootstrap/js/bootstrap.bundle.min.js")" 200

echo "== accounts"
curl -s -c "$JAR" -o /dev/null "$BASE/accounts/register/"
code=$(curl -s -b "$JAR" -c "$JAR" -o /dev/null -w '%{http_code}' -H "Referer: $BASE/" \
  --data-urlencode "csrfmiddlewaretoken=$(csrf)" --data-urlencode "full_name=Smoke Test" \
  --data-urlencode "email=$EMAIL" --data-urlencode "password1=$PW" --data-urlencode "password2=$PW" \
  --data-urlencode "accept_terms=on" "$BASE/accounts/register/")
check "register -> redirect" "$code" 302
check "chat page after login" "$(curl -s -b "$JAR" -o /dev/null -w '%{http_code}' "$BASE/chat/")" 200

echo "== chat (AJAX)"
loc=$(curl -s -b "$JAR" -c "$JAR" -o /dev/null -w '%{redirect_url}' -H "Referer: $BASE/" \
  --data-urlencode "csrfmiddlewaretoken=$(csrf)" -d "language=ja&difficulty=beginner" "$BASE/chat/new/")
SID="$(echo "$loc" | sed -E 's#.*/chat/([0-9]+)/.*#\1#')"
[ -n "$SID" ] && ok "create chat session ($SID)" || bad "create chat session" "$loc"
R="$(post "$BASE/chat/$SID/send/" -H 'Content-Type: application/json' -d '{"message":"สวัสดี สอนคำว่าขอบคุณหน่อย"}')"
if present "$(echo "$R" | json reply)"; then ok "AI replied"; else echo "  info  no AI reply (expected when no AI key is set): $(echo "$R" | json error)"; fi
check "chat detail page" "$(curl -s -b "$JAR" -o /dev/null -w '%{http_code}' "$BASE/chat/$SID/")" 200

echo "== community (AJAX)"
# posting is a plain form: published -> feed?ryu=<id>, AI asked for an edit -> feed (suggestion modal)
loc=$(curl -s -b "$JAR" -c "$JAR" -o /dev/null -w '%{redirect_url}' -H "Referer: $BASE/" \
  --data-urlencode "csrfmiddlewaretoken=$(csrf)" --data-urlencode "content=ทดสอบโพสต์จาก smoke test" "$BASE/community/post/new/")
PID="$(echo "$loc" | sed -nE 's#.*[?&]ryu=([0-9]+).*#\1#p')"
if [ -n "$PID" ]; then ok "post published (id $PID)"
elif echo "$loc" | grep -qE '/community/$'; then ok "post sent to P'Ryu suggestion"
else bad "create post" "redirect '$loc'"; fi
if [ -n "$PID" ]; then
  check "like toggle on"  "$(post "$BASE/community/post/$PID/like/" | json active)" True
  check "like toggle off" "$(post "$BASE/community/post/$PID/like/" | json active)" False
  RYU="$(post "$BASE/community/post/$PID/ryu/" | json created)"
  echo "  info  ryu comment created=$RYU (False is normal in degraded mode)"
  # P'Ryu's comment counts too when the AI is up
  if [ "$RYU" = "True" ]; then WANT=2; else WANT=1; fi
  check "comment" "$(post "$BASE/community/post/$PID/comment/" -d 'body=ความเห็นทดสอบ' | json count)" "$WANT"
fi
present "$(curl -s -b "$JAR" -H 'X-Requested-With: XMLHttpRequest' "$BASE/community/" | json html)" && ok "feed returns JSON fragment" || bad "feed JSON" "no html key"
check "search page" "$(curl -s -b "$JAR" -o /dev/null -w '%{http_code}' "$BASE/community/search/?q=smoke")" 200

echo "== ai-service auth"
check "no token -> 401" "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$AI/v1/chat" -H 'Content-Type: application/json' -d '{"message":"x"}')" 401

echo; echo "passed: $pass   failed: $fail"; [ "$fail" -eq 0 ]

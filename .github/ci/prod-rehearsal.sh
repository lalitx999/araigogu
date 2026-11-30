#!/usr/bin/env bash
# Boots the real production stack (MySQL, ai-service, gunicorn, Caddy/HTTPS) and checks what unit tests can't:
# smoke test over HTTPS, Caddy's /media/ rules, uploads surviving a restart, gthread workers,
# the secret checks, and a full backup -> damage -> restore round trip.
set -euo pipefail
cd "$(dirname "$0")/../.."
export COMPOSE_PROJECT_NAME=araigogu-ci
export COMPOSE_FILE=docker-compose.prod.yml:.github/ci/prod-override.yml
export ENV_FILE=.env.ci
export CURL_HOME="$PWD/.github/ci"  # .curlrc: accept Caddy's local certificate
BASE=https://localhost:8443
C=(docker compose --env-file "$ENV_FILE")
step() { echo; echo "::group::$1"; }
done_() { echo "::endgroup::"; }
fail() { echo "::error::$1"; exit 1; }
code() { curl -s -o /dev/null -w '%{http_code}' "$1"; }
users() { "${C[@]}" exec -T web python manage.py shell -c "from accounts.models import User; print(User.objects.count())" | tail -n 1; }

secret() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }
cat > "$ENV_FILE" <<ENV
DOMAIN=localhost
DJANGO_SECRET_KEY=$(secret 48)
DB_NAME=araigogu
DB_USER=araigogu
DB_PASSWORD=$(secret 16)
DB_ROOT_PASSWORD=$(secret 16)
AI_INTERNAL_TOKEN=$(secret 32)
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
ENV

step "start the stack"
"${C[@]}" up -d --build --wait --wait-timeout 300
done_

step "gunicorn runs gthread workers"
"${C[@]}" logs web | grep -q "Using worker: gthread" || fail "web is not using gthread workers"
done_

step "smoke test over HTTPS through Caddy"
scripts/smoke.sh "$BASE" http://127.0.0.1:18001
done_

step "Caddy /media/: serves images with safe headers, refuses everything else"
"${C[@]}" exec -T web sh -c 'mkdir -p /app/media/ci &&
  python -c "from PIL import Image; Image.new(\"RGB\", (4, 4)).save(\"/app/media/ci/probe.webp\")" &&
  printf "<script>alert(1)</script>" > /app/media/ci/evil.html &&
  printf "<svg xmlns=\"http://www.w3.org/2000/svg\"/>" > /app/media/ci/evil.svg'
[ "$(code $BASE/media/ci/probe.webp)" = 200 ] || fail "image not served from /media/"
[ "$(code $BASE/media/ci/evil.html)" = 404 ] || fail "/media/ served an .html file"
[ "$(code $BASE/media/ci/evil.svg)" = 404 ] || fail "/media/ served an .svg file"
[ "$(code $BASE/media/ci/)" = 404 ] || fail "/media/ lists directories"
headers="$(curl -sI "$BASE/media/ci/probe.webp")"
echo "$headers" | grep -qi "^content-security-policy: default-src 'none'" || fail "no sandbox CSP on media"
echo "$headers" | grep -qi "^x-content-type-options: nosniff" || fail "no nosniff on media"
done_

step "uploads survive recreating the containers"
"${C[@]}" down
"${C[@]}" up -d --wait --wait-timeout 300
[ "$(code $BASE/media/ci/probe.webp)" = 200 ] || fail "media lost after down/up"
done_

step "web refuses to boot with placeholder secrets"
# grep for our own message, so a failure for any other reason (e.g. no DB) can't pass this check
for var in DJANGO_SECRET_KEY AI_INTERNAL_TOKEN; do
  out="$("${C[@]}" run --rm --no-deps -T -e "$var=change-me" web python -c "import django; django.setup()" 2>&1 || true)"
  echo "$out" | grep -q "$var is .*placeholder" || { echo "$out"; fail "web did not refuse $var=change-me"; }
done
done_

step "backup -> damage -> restore"
before="$(users)"
[ "$before" -ge 1 ] || fail "expected the smoke test user in the database"
scripts/backup.sh
db_dump="$(ls -t backups/araigogu-*.sql.gz | head -n 1)"
media_tar="$(ls -t backups/media-*.tar.gz | head -n 1)"
"${C[@]}" exec -T web python manage.py shell -c "from accounts.models import User; User.objects.all().delete()"
"${C[@]}" exec -T web rm /app/media/ci/probe.webp
[ "$(users)" = 0 ] && [ "$(code $BASE/media/ci/probe.webp)" = 404 ] || fail "could not damage the data"
echo restore | scripts/restore.sh "$db_dump" "$media_tar"
"${C[@]}" up -d --wait --wait-timeout 300 web
[ "$(users)" = "$before" ] || fail "users not restored ($(users) != $before)"
[ "$(code $BASE/media/ci/probe.webp)" = 200 ] || fail "media not restored"
scripts/smoke.sh "$BASE" http://127.0.0.1:18001 > /dev/null || fail "site broken after restore"
done_

echo; echo "production rehearsal passed"

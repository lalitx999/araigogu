from django.db import connection
from django.http import JsonResponse

from ai_client import budget, client


def _db_ok() -> bool:
    try:
        connection.ensure_connection()
    except Exception:
        return False
    return True


def healthz(request):
    """Liveness, for the container healthcheck: is this process up and can it reach the database?
    It must not depend on ai-service, or an AI outage would make Docker restart a healthy web container."""
    if not _db_ok():
        return JsonResponse({"status": "db_down"}, status=503)
    return JsonResponse({"status": "ok"})


def healthz_full(request):
    """For an external uptime monitor (UptimeRobot, Better Stack, ...): 503 when users can't get answers.

    db: ok | down. ai: ok | degraded (every provider failing) | no_providers | down (unreachable).
    budget is informational only (pausing guests/members at the daily cap is intended, not an outage).
    Public on purpose, so it says only states, never provider errors.
    """
    db = "ok" if _db_ok() else "down"
    ai_health = client.health()
    ai = "down" if ai_health is None else str(ai_health.get("status", "down"))
    if not budget.allows():
        spend = "paused"
    elif not budget.allows_guests():
        spend = "guests_paused"
    else:
        spend = "ok"
    healthy = db == "ok" and ai == "ok"
    body = {"status": "ok" if healthy else "degraded", "db": db, "ai": ai, "budget": spend}
    response = JsonResponse(body, status=200 if healthy else 503)
    response["Cache-Control"] = "no-store"
    return response

from django.contrib import admin
from django.db.models import Sum
from django.utils import timezone

from .models import AIUsage
from .usage import estimated_cost


@admin.register(AIUsage)
class AIUsageAdmin(admin.ModelAdmin):
    list_display = ("day", "kind", "provider", "model", "requests", "prompt_tokens", "completion_tokens", "cost")
    list_filter = ("kind", "provider")
    date_hierarchy = "day"
    change_list_template = "admin/ai_client/aiusage/change_list.html"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="est. USD")
    def cost(self, row):
        value = estimated_cost(row)
        return "-" if value is None else f"{value:.4f}"

    def changelist_view(self, request, extra_context=None):
        from django.conf import settings
        today = AIUsage.objects.filter(day=timezone.localdate())
        totals = today.aggregate(requests=Sum("requests"), prompt=Sum("prompt_tokens"), completion=Sum("completion_tokens"))
        tokens = (totals["prompt"] or 0) + (totals["completion"] or 0)
        costs = [estimated_cost(r) for r in today]
        extra_context = {**(extra_context or {}), "today": {
            "requests": totals["requests"] or 0,
            "tokens": tokens,
            "budget": settings.AI_DAILY_TOKEN_BUDGET,
            "percent": round(100 * tokens / settings.AI_DAILY_TOKEN_BUDGET) if settings.AI_DAILY_TOKEN_BUDGET else None,
            "cost": sum(c for c in costs if c is not None) if any(c is not None for c in costs) else None,
            "unpriced": any(c is None for c in costs),
        }}
        return super().changelist_view(request, extra_context)

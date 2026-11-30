from django.contrib import admin

from .models import Payment, Subscription


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plan", "period", "amount", "paid_amount", "status", "reason", "slip_date", "created_at")
    list_filter = ("status", "plan", "period", "reason")
    search_fields = ("user__email", "trans_ref", "sender_name")
    readonly_fields = [f.name for f in Payment._meta.fields]

    def has_add_permission(self, request):
        return False  # payments come only from verified slips; give time by hand under Subscriptions


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plan", "period", "starts_at", "ends_at", "payment")
    list_filter = ("plan", "period")
    search_fields = ("user__email",)
    raw_id_fields = ("user", "payment")

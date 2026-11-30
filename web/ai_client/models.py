from django.db import models


class AIUsage(models.Model):
    """Tokens billed per day, per provider/model and per kind of call (one row each, counters added up)."""

    KINDS = [("chat", "chat"), ("moderate", "moderate"), ("comment", "comment")]
    day = models.DateField()
    kind = models.CharField(max_length=20, choices=KINDS)
    provider = models.CharField(max_length=30)
    model = models.CharField(max_length=80)
    requests = models.PositiveIntegerField(default=0)
    prompt_tokens = models.PositiveBigIntegerField(default=0)
    completion_tokens = models.PositiveBigIntegerField(default=0)

    class Meta:
        verbose_name = "AI usage (per day)"
        verbose_name_plural = "AI usage (per day)"
        ordering = ["-day", "provider", "model", "kind"]
        constraints = [models.UniqueConstraint(fields=["day", "kind", "provider", "model"], name="uniq_ai_usage_row")]

    def __str__(self):
        return f"{self.day} {self.kind} {self.provider}/{self.model}"

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

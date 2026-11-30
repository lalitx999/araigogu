from django.core.management.base import BaseCommand

from chat.services import quota_service


class Command(BaseCommand):
    help = "Delete daily quota counters older than --days (default 7). Run once a day, e.g. from cron."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)

    def handle(self, *args, days, **options):
        self.stdout.write(f"deleted {quota_service.prune(days)} old usage counters")

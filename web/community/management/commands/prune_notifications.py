from django.core.management.base import BaseCommand

from community import notifications


class Command(BaseCommand):
    help = "Delete read notifications older than --days (default 90). Run daily from cron."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=notifications.KEEP_DAYS)

    def handle(self, *args, days, **options):
        self.stdout.write(f"deleted {notifications.prune(days)} read notifications older than {days} days")

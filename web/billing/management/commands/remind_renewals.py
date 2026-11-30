from django.core.management.base import BaseCommand

from billing import services


class Command(BaseCommand):
    help = "Notify and e-mail people whose paid plan ends within 3 days and isn't renewed. Run daily from cron."

    def handle(self, *args, **options):
        self.stdout.write(f"sent {services.remind_renewals()} renewal reminders")

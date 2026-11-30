from django.core.management.base import BaseCommand, CommandError

from accounts import legacy


class Command(BaseCommand):
    help = "Import users, chats and community data from the old PHP site's phpMyAdmin dump (once)."

    def add_arguments(self, parser):
        parser.add_argument("dump", help="path to the .sql dump")
        parser.add_argument("--dry-run", action="store_true", help="do everything, then roll back")

    def handle(self, *args, dump, dry_run, **options):
        try:
            stats = legacy.run(dump, dry_run=dry_run)
        except legacy.AlreadyImported as e:
            raise CommandError(str(e)) from e
        for key in sorted(stats):
            self.stdout.write(f"  {key:45} {stats[key]}")
        self.stdout.write(self.style.WARNING("dry run: nothing was saved") if dry_run else
                          self.style.SUCCESS("imported"))

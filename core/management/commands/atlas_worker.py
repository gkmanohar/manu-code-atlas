from django.core.management.base import BaseCommand

from core import worker


class Command(BaseCommand):
    help = "Run the MANU Code Atlas background worker (scans, exports)."

    def add_arguments(self, parser):
        parser.add_argument("--drain", action="store_true", help="process queued jobs and exit")
        parser.add_argument("--poll", type=float, default=1.0)

    def handle(self, *args, drain=False, poll=1.0, **kw):
        if drain:
            worker.run_pending()
            return
        self.stdout.write("MANU Code Atlas worker started")
        worker.run_forever(poll=poll)

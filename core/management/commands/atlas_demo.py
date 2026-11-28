"""Register the bundled demonstration fixture as a clearly labelled demo project and scan it."""
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

from core import services, worker
from core.models import Project


class Command(BaseCommand):
    help = "Add the demonstration project (synthetic fixture with known relationships)."

    def handle(self, *a, **kw):
        call_command("migrate", verbosity=0)  # works on a fresh install, before atlas_serve has run
        root = Path(settings.BASE_DIR) / "tests" / "fixtures" / "atlas_demo"
        p, _ = Project.objects.get_or_create(name="Demo — Atlas fixture", defaults={
            "root_path": str(root), "source_kind": "demo", "is_demo": True, "workspace": "Demo"})
        services.start_scan(p)
        worker.run_pending()
        self.stdout.write(self.style.SUCCESS(f"Demo project #{p.pk} scanned."))

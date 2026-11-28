"""Start the local server (Waitress, loopback only) and a worker process. Ctrl+C stops both."""
import atexit
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

from core.tokens import current_token, rotate


class Command(BaseCommand):
    help = "Run MANU Code Atlas locally (web server + background worker)."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8642)
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--workers", type=int, default=1)
        parser.add_argument("--no-browser", action="store_true")
        parser.add_argument("--rotate-token", action="store_true")

    def handle(self, *args, port, host, workers, no_browser, rotate_token, **kw):
        if host not in ("127.0.0.1", "localhost", "::1"):
            self.stderr.write(self.style.WARNING(
                f"Binding to {host} exposes your projects to the network. Only do this deliberately."))
        call_command("migrate", verbosity=0)
        call_command("collectstatic", interactive=False, verbosity=0)
        from core.relocate import relocate_all
        n = relocate_all()
        if n:
            self.stdout.write(f"Updated the folder location of {n} project(s) after Atlas was moved.")
        token = rotate() if rotate_token else current_token()
        manage_py = str(Path(settings.BASE_DIR) / "manage.py")
        spawn = lambda: subprocess.Popen([sys.executable, manage_py, "atlas_worker"], cwd=str(settings.BASE_DIR))
        procs = [spawn() for _ in range(max(1, workers))]
        stopping = threading.Event()

        def supervise():
            restarts = []
            while not stopping.wait(3):
                for i, p in enumerate(procs):
                    code = p.poll()
                    if code is None:
                        continue
                    now = time.time()
                    restarts[:] = [t for t in restarts if now - t < 60]
                    if len(restarts) >= 5:
                        self.stderr.write(self.style.ERROR(
                            f"Background worker keeps stopping (exit code {code}). Scans will wait in the queue. "
                            f"See {settings.DATA_DIR / 'logs' / 'worker.log'}"))
                        stopping.wait(30)
                        continue
                    self.stderr.write(self.style.WARNING(f"Background worker stopped (exit code {code}); restarting it."))
                    restarts.append(now)
                    procs[i] = spawn()
        threading.Thread(target=supervise, name="atlas-worker-supervisor", daemon=True).start()

        def stop():
            stopping.set()
            for p in procs:
                p.terminate()
            for p in procs:
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
        atexit.register(stop)
        url = f"http://{host}:{port}/?token={token}"
        self.stdout.write(self.style.SUCCESS(f"MANU Code Atlas running. Open: {url}"))
        self.stdout.write(f"Data directory: {settings.DATA_DIR}")
        if not no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        from waitress import serve
        from atlas_site.wsgi import application
        try:
            serve(application, host=host, port=port, threads=8, ident="manu-code-atlas")
        finally:
            stop()

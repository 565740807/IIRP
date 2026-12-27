"""Migrate, seed and serve a disposable browser stack with a frozen application clock.

Beside the owner's web process, a read-only guest process (``IIRP_GUEST=1``) serves the same
test database on the next port, connected as the guest role that ``iirp.dbroles`` grants. A
request naming a VPN login (``Tailscale-User-Login``) is that guest, with a sandbox of their own.
No worker runs; the owner's process carries out guests' requests for work each second
(``request_runner``), so the jobs they plan stay queued and nothing is asked outside.
"""

import argparse
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.request import urlopen

from freezegun import configure, freeze_time

from scripts.e2e_data import require_test_database

# Requests a test sends from Node (route.fetch, page.request) share a pool of keep-alive
# connections that never expire on the client. With uvicorn's default of 5 s, a request sent on
# an idle connection just as the server closes it is reset (ECONNRESET, "socket hang up") before
# the application reads it; unlike Chromium, Playwright does not resend it. Every request context
# and its connections end with its test, so the server keeps idle connections open for longer
# than any test runs.
KEEP_ALIVE_SECONDS = 600


def guest_process(args):
    """Start the guest process, connected as the guest role, and wait until it answers."""
    from iirp import dbroles
    from iirp.config import settings
    from sqlalchemy.engine import make_url

    # The role belongs to the PostgreSQL server, which every clock of a run shares: the run
    # gives all of them one password, and no clock turns the role off.
    password = settings().guest_db_password or secrets.token_hex(16)
    dbroles.ensure(password)
    url = make_url(settings().database_url).set(username=dbroles.ROLE, password=password)
    # The guest process does not start without an identity key (iirp.guest); the owner's
    # process knows it too, to find a guest's sandbox (``expire_route``).
    os.environ.setdefault("IIRP_GUEST_PRINCIPAL_KEY", secrets.token_hex(32))
    environment = {**os.environ, "IIRP_GUEST": "1",
                   "IIRP_DATABASE_URL": url.render_as_string(hide_password=False)}
    environment.pop("IIRP_GUEST_DB_PASSWORD", None)
    child = subprocess.Popen([sys.executable, "-m", "scripts.e2e_server", "--guest",
                              "--clock", args.clock, "--output", str(args.output),
                              "--port", str(args.guest_port)], env=environment)
    for _ in range(180):
        if child.poll() is not None:
            raise SystemExit("The guest web process exited")
        try:
            with urlopen(f"http://127.0.0.1:{args.guest_port}/health/ready", timeout=1) as response:
                if response.status == 200:
                    return child
        except OSError:
            pass
        time.sleep(0.5)
    child.terminate()
    raise SystemExit("The guest web process did not become ready")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clock", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18081)
    parser.add_argument("--guest-port", type=int, help="the guest process's port (default: --port + 1)")
    parser.add_argument("--guest", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.guest_port = args.guest_port or args.port + 1
    require_test_database()
    guest = None
    if not args.guest:
        from alembic import command
        from iirp.extensions import alembic_config

        command.upgrade(alembic_config(), "heads")
        guest = guest_process(args)
    try:
        serve(args)
    finally:
        if guest:
            guest.terminate()
            try:
                guest.wait(timeout=10)
            except subprocess.TimeoutExpired:
                guest.kill()
                guest.wait()


def expire_route(app):
    """For the browser tests only: a guest's saved data, moved 3 hours and a minute back.

    The database clock is real while the application's is frozen, so a test cannot wait for
    a sandbox to end; this ends it as time would: by its own times, which the guest's row
    level security compares with ``now()``.
    """
    from fastapi import Body
    from iirp.db import session
    from iirp.guest import LIFETIME, principal_of
    from sqlalchemy import text

    @app.post("/api/e2e/guest-sandbox/expire", include_in_schema=False)
    def expire(login: str = Body(embed=True)):
        principal = principal_of(login, os.environ["IIRP_GUEST_PRINCIPAL_KEY"])
        with session() as s, s.begin():
            moved = s.execute(text(
                "UPDATE guest_sandbox SET created_at = created_at - :back,"
                " expires_at = expires_at - :back WHERE principal = :principal"),
                {"back": LIFETIME + timedelta(minutes=1), "principal": principal}).rowcount
        return {"moved": moved}


def request_runner():
    """Guests' requests for work, carried out each second as the worker's round would.

    No worker runs here, so a job a guest's request plans never finishes: the jobs of earlier
    tests would soon hold all guests' share of the queue and keep every later request waiting.
    The share is lifted for this stack only (the product's stays ``MAX_GUEST_JOBS``)."""
    from iirp.guest import requests

    requests.MAX_GUEST_JOBS = 1000

    def loop():
        while True:
            requests.tick()
            time.sleep(1)

    threading.Thread(target=loop, name="guest-requests", daemon=True).start()


def serve(args):
    # Framework schema classes must inherit real datetime types before Freezegun patches them.
    import uvicorn
    from iirp.api.app import app

    # Included routers construct effective field adapters lazily; OpenAPI prepares
    # them with real datetime types before application modules use the fixed clock.
    app.openapi()
    # Real monotonic time keeps the server's asyncio timers working. Date/time
    # reads in application modules and SQLAlchemy Python defaults stay frozen.
    # Sync FastAPI routes run in AnyIO worker threads. Freezegun's default
    # threading exclusion would let those routes see the real wall clock.
    configure(default_ignore_list=[])
    with freeze_time(args.clock, real_asyncio=True, ignore=["uvicorn"]):
        if not args.guest:
            from scripts.e2e_data import seed

            seed(args.output / "fixtures.json")
            expire_route(app)
            request_runner()
        uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="warning",
                    timeout_keep_alive=KEEP_ALIVE_SECONDS)


if __name__ == "__main__":
    main()

"""Implementation of ./iirp: services, tests and dev tools via Docker Compose (Linux and macOS)."""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def runtime_hooks():
    """Checkout-local build contributions disappear with their owning directory."""
    found = []
    for path in sorted((ROOT / "scripts").glob("*/runtime.py")):
        spec = importlib.util.spec_from_file_location("runtime_hook", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        found.append(module)
    if len(found) > 1:
        raise SystemExit("Only one runtime build owner may be installed")
    return found


def hook_commands():
    """Extra ./iirp actions a checkout-local runtime owner provides (``COMMANDS``)."""
    return {name: command for hook in runtime_hooks()
            for name, command in getattr(hook, "COMMANDS", {}).items()}


def build_runtime(selected, args=()):
    hooks = runtime_hooks()
    if hooks:
        hooks[0].build(_app_image(), args)
    else:
        run(selected + ["build", *args, "web"])


def selected_project():
    project = os.environ.get("IIRP_COMPOSE_PROJECT", "iirp2")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project):
        raise SystemExit("Invalid IIRP_COMPOSE_PROJECT")
    return project


def env_path():
    env_file = Path(os.environ.get("IIRP_COMPOSE_ENV_FILE", ROOT / "deploy/.env"))
    return env_file if env_file.is_absolute() else ROOT / env_file


def create_env():
    """First start: write the private config from deploy/.env.example (mode 600, random DB password).

    Returns False when the file already exists. Refuses when the project's database
    volume exists, since a new password would not match the one it was created with.
    """
    env_file = env_path()
    if env_file.exists() or env_file.is_symlink():
        return False
    if subprocess.run(["docker", "version"], capture_output=True).returncode:
        # Without Docker's answer an existing database volume would go unnoticed.
        raise SystemExit("Docker does not answer: start it (and check that this user may use it), "
                         "then run the command again.")
    volume = selected_project() + "_postgres-data"
    if subprocess.run(["docker", "volume", "inspect", volume], capture_output=True).returncode == 0:
        raise SystemExit(f"{env_file} is missing but the database volume {volume} exists; restore the "
                         "original file instead of creating a new password")
    text = (ROOT / "deploy/.env.example").read_text()
    text = text.replace("REPLACE_WITH_PRIVATE_URL_SAFE_PASSWORD", secrets.token_urlsafe(32))
    env_file.parent.mkdir(parents=True, exist_ok=True)
    # Whole or not at all: a file cut short by a full disk or a power cut would count as the
    # configuration from then on. mkstemp makes it with mode 600.
    descriptor, temporary = tempfile.mkstemp(dir=env_file.parent, prefix=f".{env_file.name}.")
    try:
        with os.fdopen(descriptor, "w") as target:
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, env_file)  # fails, unlike a rename, when the file exists by now
    finally:
        os.unlink(temporary)
    print(f"Created {env_file} (mode 600) with a random database password.", flush=True)
    return True


def compose():
    """Explicit project selection also isolates images, ports, config and volumes.

    The existing installation keeps its defaults. A non-default project must
    supply a complete isolated profile; partial overrides fail before Docker.
    Never read or print credentials here; Compose owns private env parsing.
    """
    project = selected_project()
    env_file = env_path()
    if env_file.is_symlink() or not env_file.is_file():
        raise SystemExit(f"Missing private configuration {env_file}; run ./iirp start to create it")
    if project != "iirp2":
        if env_file.resolve() == (ROOT / "deploy/.env").resolve():
            raise SystemExit("An isolated project requires its own IIRP_COMPOSE_ENV_FILE")
        port = os.environ.get("IIRP_HTTP_PORT", "")
        database = os.environ.get("IIRP_DB_NAME", "")
        if not port.isdigit() or not 1024 <= int(port) <= 65535 or int(port) == 18081:
            raise SystemExit("An isolated project requires IIRP_HTTP_PORT != 18081 (1024..65535)")
        if not re.fullmatch(r"iirp_v1_test_[a-z0-9_]{1,40}", database):
            raise SystemExit("An isolated project requires an iirp_v1_test_* database")
        # Exported shell values outrank private env-file values in Compose.
        os.environ["IIRP_APP_IMAGE"] = project + "-app:local"
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "--env-file",
        str(env_file),
        "-f",
        str(ROOT / "deploy/compose.yaml"),
    ]
    if env_setting(env_file, "IIRP_BACKUP_HOST_DIR"):
        command.extend(["-f", str(ROOT / "deploy/compose.backup-dir.yaml")])
    if guest_port(env_file):
        command.extend(["-f", str(ROOT / "deploy/compose.guest.yaml")])
    if restore_ready(env_file):
        command.extend(["-f", str(ROOT / "deploy/compose.restore-db.yaml")])
        if env_setting(env_file, "IIRP_RESTORE_DEVICE"):
            command.extend(["-f", str(ROOT / "deploy/compose.restore-limit.yaml")])
        restore_owner(env_file)
    for hook in runtime_hooks():
        for path in hook.COMPOSE_FILES:
            command.extend(["-f", str(path)])
        # A runtime owner's optional mounts, each added only when its key is set.
        for key, path in getattr(hook, "OPTIONAL_COMPOSE_FILES", {}).items():
            if env_setting(env_file, key):
                command.extend(["-f", str(path)])
    return command


def env_setting(env_file, key):
    """One non-secret deployment setting, such as an optional host directory to mount.

    Compose cannot mount a directory conditionally, so such a mount lives in its own
    file, added only when the key is set (the shell's value wins, as in Compose).
    """
    if key in os.environ:
        return os.environ[key].strip()
    for line in env_file.read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == key:
            return value.strip().strip("\"'")
    return ""


def guest_port(env_file):
    """The read-only guest entry's port (IIRP_GUEST_PORT), or "" while the entry is off."""
    port = env_setting(env_file, "IIRP_GUEST_PORT")
    http = os.environ.get("IIRP_HTTP_PORT") or env_setting(env_file, "IIRP_HTTP_PORT") or "18081"
    if port and (not port.isdigit() or not 1024 <= int(port) <= 65535 or port == http):
        raise SystemExit("IIRP_GUEST_PORT must be a free port (1024..65535) other than the page's")
    if port and not env_setting(env_file, "IIRP_OWNER_LOGINS").strip(", "):
        # Without the owner's logins, access rules that let a guest reach the owner's port
        # would give them everything; the entry stays off until they are listed.
        if "IIRP_OWNER_LOGINS" not in _WARNED:
            _WARNED.add("IIRP_OWNER_LOGINS")
            print("Warning: IIRP_GUEST_PORT is set but IIRP_OWNER_LOGINS is empty, so the guest "
                  "entry is not started (and a running one is removed). List your own VPN "
                  "login names in IIRP_OWNER_LOGINS (comma separated; see deploy/.env.example) "
                  "so the owner's page refuses everyone else, then ./iirp start.",
                  file=sys.stderr, flush=True)
        return ""
    return port


# Random values the guest entry needs: the guest database role's password, and the key that
# turns each guest's VPN login into the name of their sandbox (iirp.guest).
GUEST_SECRETS = {"IIRP_GUEST_DB_PASSWORD": "guest database password",
                 "IIRP_GUEST_PRINCIPAL_KEY": "guest identity key"}


def guest_password(env_file):
    """With the guest entry on, append each missing random value of GUEST_SECRETS to the private
    env file, as for the database password; the file stays mode 600."""
    if not guest_port(env_file):
        return
    for name, what in GUEST_SECRETS.items():
        if env_setting(env_file, name):
            continue
        text = env_file.read_text()
        with os.fdopen(os.open(env_file, os.O_WRONLY | os.O_APPEND), "a") as target:
            target.write("\n" * bool(text and not text.endswith("\n"))
                         + f"{name}={secrets.token_urlsafe(32)}\n")
        os.chmod(env_file, 0o600)
        print(f"Added a random {what} to {env_file} (mode 600).", flush=True)


def remove_guest(project):
    """Compose does not stop a service from a file it no longer reads, so with the guest entry
    off its container is removed by name. web loses the guest password, so Compose recreates
    it, and its start locks the guest role."""
    subprocess.run(["docker", "rm", "-f", f"{project}-web-guest-1"], capture_output=True)


# Compose's default for IIRP_RESTORE_HOST_DIR, relative to deploy/.
DEFAULT_RESTORE_DIR = "../runtime/restore-check"


def restore_directory(env_file):
    """The restore check's host directory: restore-db's data."""
    path = Path(env_setting(env_file, "IIRP_RESTORE_HOST_DIR") or DEFAULT_RESTORE_DIR).expanduser()
    return path if path.is_absolute() else (ROOT / "deploy" / path).resolve()


def restore_owner(env_file):
    """restore-db runs as the directory's owner unless IIRP_RESTORE_HOST_UID/GID say otherwise
    (PostgreSQL only uses a data directory it owns)."""
    path = restore_directory(env_file)
    if not path.is_dir():
        return
    owner = path.stat()
    for key, value in (("IIRP_RESTORE_HOST_UID", owner.st_uid),
                       ("IIRP_RESTORE_HOST_GID", owner.st_gid)):
        if not env_setting(env_file, key):
            os.environ[key] = str(value)


def restore_ready(env_file):
    """Whether restore-db can run: its host directory exists. The default one, which the
    template of deploy/.env names, is created here, as the current user, before any Compose
    action would have Docker create it owned by root. Any other is never created (a missing
    one usually means its disk is not mounted): restore-db is then left out with a warning,
    and everything else runs."""
    path = restore_directory(env_file)
    if path.is_dir():
        return True
    if path.resolve() == (ROOT / "deploy" / DEFAULT_RESTORE_DIR).resolve():
        path.mkdir(parents=True, mode=0o700)
        return True
    if path not in _WARNED:
        _WARNED.add(path)
        print(f"Warning: IIRP_RESTORE_HOST_DIR {path} does not exist, so the restore check's "
              "server (restore-db) is not started and restore checks fail until it does. "
              "Mount its disk or create the directory, then ./iirp restart.",
              file=sys.stderr, flush=True)
    return False


_WARNED = set()


def start_services(selected):
    """Start every service and wait until healthy; restore-db last and on its own, so a
    restore server that does not come up is a warning, not a failed start."""
    services = subprocess.run(selected + ["config", "--services"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.split()
    if "web-guest" not in services:
        remove_guest(selected_project())
    run(selected + ["up", "-d", "--no-build", "--wait",
                    *[name for name in services if name != "restore-db"]])
    if "restore-db" not in services:
        return
    started = subprocess.run(selected + ["up", "-d", "--no-build", "--wait", "--wait-timeout",
                                         str(RESTORE_WAIT_SECONDS), "restore-db"], cwd=ROOT)
    if started.returncode:
        print("Warning: the restore check's server (restore-db) is not healthy; IIRP runs, but "
              "restore checks fail until it is. See ./iirp status and its log.",
              file=sys.stderr, flush=True)


# Seconds ./iirp start waits for restore-db to become healthy.
RESTORE_WAIT_SECONDS = 180


def restore(selected, args):
    """Restore a backup as this installation's data (scripts/backup.py restore), with only the
    database running: web would create the tables of a new installation first."""
    running = [name for name in subprocess.run(
        selected + ["ps", "--services", "--status", "running"], cwd=ROOT, check=True,
        capture_output=True, text=True).stdout.split() if name in ("web", "web-guest", "worker")]
    if args and running:
        raise SystemExit(f"{', '.join(running)} of this installation is running. A restore needs a "
                         "new installation, before its first ./iirp start; it never replaces the "
                         "data of one in use.")
    # Listing builds nothing in an installation that has its image.
    if args or subprocess.run(["docker", "image", "inspect", _app_image()],
                              capture_output=True).returncode:
        build_runtime(selected)
    if args:
        run(selected + ["up", "-d", "--no-build", "--wait", "postgres"])
    backup_script(selected, "restore", *args)
    if args:
        print("Next: check deploy/.env (its settings and keys are in no backup), then ./iirp start. "
              "Keys entered on the pages are left out of backups too: enter them again.")


def backup_script(selected, *args):
    """scripts/backup.py in a container of its own, with the worker's mounts and memory limit.
    A manifest takes half a gigabyte to read: inside web's limit that pushed the page's memory
    out to the disk and came near the point where the kernel ends the process."""
    run(selected + ["run", "--rm", "--no-deps", "-T", "worker", "python", "scripts/backup.py",
                    *args])


def run(args):
    return subprocess.run([str(value) for value in args], cwd=ROOT, check=True)


# The image keeps no compiled bytecode (PYTHONDONTWRITEBYTECODE), so every test worker and every
# process a test starts would compile the whole application and its packages again. Runs of this
# checkout share one cache outside the source directories.
BYTECODE_CACHE = ("-e", "PYTHONDONTWRITEBYTECODE=",
                  "-e", "PYTHONPYCACHEPREFIX=/workspace/.tools/linux-pycache")


def backend(command):
    (ROOT / ".tools").mkdir(exist_ok=True)
    # Credentials stay in Compose; this joins the selected project's network.
    # Tests use isolated_tests() instead, never this database server.
    port = os.environ.get("IIRP_DEV_HTTP_PORT")
    if port and (not port.isdigit() or not 1024 <= int(port) <= 65535):
        raise SystemExit("IIRP_DEV_HTTP_PORT 必须是1024—65535的本地端口")
    ports = ["-p", f"127.0.0.1:{port}:{port}"] if port else []
    return run(
        compose()
        + [
            "run",
            "--rm",
            "--no-deps",
            "-T",
            *ports,
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--entrypoint",
            "sh",
            "-v",
            f"{ROOT}:/workspace",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace/backend",
            *BYTECODE_CACHE,
            "-e",
            "IIRP_RUNTIME_DIR=/tmp/iirp-check-runtime",
            "-e",
            "UV_PROJECT_ENVIRONMENT=/workspace/.tools/linux-python",
            "-e",
            "UV_CACHE_DIR=/workspace/.tools/linux-uv-cache",
            "web",
            "-c",
            'uv sync --frozen --no-editable >&2 && /workspace/.tools/linux-python/bin/python scripts/sync_extras.py >&2 && exec "$@"',
            "sh",
            *command,
        ]
    )


def _postgres_image():
    for line in (ROOT / "deploy/compose.yaml").read_text().splitlines():
        if line.strip().startswith("image: postgres:"):
            return line.split("image:", 1)[1].strip()
    raise SystemExit("PostgreSQL image not found in deploy/compose.yaml")


def _app_image():
    # Compose resolves IIRP_APP_IMAGE from the shell or the private env file.
    images = subprocess.run(
        compose() + ["config", "--images"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.split()
    app = [image for image in images if not image.startswith("postgres:")]
    if not app:
        raise SystemExit("Application image not found; run ./iirp build first")
    return app[0]


# Parallel pytest workers (pytest-xdist): a worker's Python process and its share of the temporary
# server take about TEST_WORKER_MEMORY; TEST_MEMORY_RESERVE stays free for the running instance.
TEST_WORKER_MEMORY = 1 << 30
TEST_MEMORY_RESERVE = 6 << 30
# The longest test file sets the time: the suite takes as long on 8 workers as on 18.
TEST_WORKERS_MAX = 8
# Docker's default is 1024 shares: under contention the running instance gets most of the CPU.
TEST_CPU_SHARES = 256
# The tests' files (backups they write and flush, runtime directories) stay in memory: on a disk
# shared with the running instance, the flushes would slow both down. The size only has to leave
# more than IIRP_MIN_FREE_BYTES free; the container's own memory limit holds what is really used.
TEST_FILES = "/tmp:rw,exec,mode=1777,size=16g"


def available_memory():
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    # macOS: Docker runs in a virtual machine sized in its own settings.
    return TEST_MEMORY_RESERVE + 4 * TEST_WORKER_MEMORY


def parallel_workers(args):
    """How many pytest workers a run starts: ``IIRP_TEST_WORKERS`` when set (1: one process).

    Otherwise the whole suite runs on one worker per CPU thread but two, as far as the available
    memory allows and at most TEST_WORKERS_MAX; a part of it (any pytest arguments) runs in one
    process.
    """
    value = os.environ.get("IIRP_TEST_WORKERS", "")
    if value:
        if not value.isdigit() or int(value) < 1:
            raise SystemExit("IIRP_TEST_WORKERS must be a whole number, at least 1")
        return int(value)
    if args:
        return 1
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    memory = (available_memory() - TEST_MEMORY_RESERVE) // TEST_WORKER_MEMORY
    return max(1, min(cpus - 2, memory, TEST_WORKERS_MAX))


def backend_tests(args):
    workers = parallel_workers(args)
    pytest = ["/workspace/.tools/linux-python/bin/python", "-m", "pytest",
              *(args or ["tests", "-q"])]
    if workers == 1:
        return isolated_tests(pytest)
    print(f"Backend tests on {workers} parallel workers", flush=True)
    if args:
        return isolated_tests([*pytest, "-n", str(workers)], workers)
    # The whole suite: tests marked ``alone`` (their result depends on an idle machine) run
    # after the others, in one process; the run fails when either part does.
    phases = ('"$@" -n "$WORKERS" -m "not alone"; first=$?; "$@" -m alone; second=$?; '
              '[ "$first" -eq 0 ] && exit "$second"; exit "$first"')
    return isolated_tests(["env", f"WORKERS={workers}", "sh", "-c", phases, "sh", *pytest],
                          workers)


# Networks of ./iirp check, test (iirp-check-*) and e2e (iirp-e2e-*); a running one is minutes old.
TEST_NETWORK = re.compile(r"iirp-(check|e2e)-[0-9a-f]{12}")
STALE_NETWORK_AGE = timedelta(days=1)


def remove_stale_networks():
    """Remove the networks that killed test runs left behind: named as above, a day old and
    without a container. Docker has few address ranges, and a network keeps one until it is
    removed. Docker itself refuses to remove a network in use."""
    listed = subprocess.run(["docker", "network", "ls", "--format", "{{.Name}}"],
                            capture_output=True, text=True)
    names = [name for name in (listed.stdout or "").split() if TEST_NETWORK.fullmatch(name)]
    if not names:
        return
    found = subprocess.run(["docker", "network", "inspect", *names], capture_output=True, text=True)
    for network in json.loads(found.stdout or "[]"):
        created = datetime.fromisoformat(network["Created"])
        if not network["Containers"] and datetime.now(timezone.utc) - created > STALE_NETWORK_AGE:
            subprocess.run(["docker", "network", "rm", network["Name"]], capture_output=True)


def stopped(_signum, _frame):
    raise KeyboardInterrupt


@contextmanager
def cleaned_up_when_stopped():
    """A run stopped by SIGTERM or a closed terminal removes its containers as Ctrl-C does."""
    previous = {number: signal.signal(number, stopped)
                for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def isolated_tests(command, workers=1):
    """Run backend tests against a throwaway PostgreSQL whose data lives in tmpfs.

    Nothing is created on the running instance's database server: the test
    container joins a private network with only this temporary server, and
    both, plus the network, are removed afterwards (also on failure). Parallel
    workers share the server (more connections and room); both containers
    yield the CPU to the running instance when it needs it.
    """
    (ROOT / ".tools").mkdir(exist_ok=True)
    name = "iirp-check-" + secrets.token_hex(6)
    password = secrets.token_hex(16)
    database = "iirp_v1_test_check"
    tmpfs = 4 + (workers - 1) // 4
    remove_stale_networks()
    with cleaned_up_when_stopped():
        return _isolated_tests(command, workers, name, password, database, tmpfs)


def _isolated_tests(command, workers, name, password, database, tmpfs):
    try:
        run(["docker", "network", "create", name])
        run([
            "docker", "run", "-d", "--rm", "--name", name + "-pg", "--network", name,
            "--tmpfs", f"/var/lib/postgresql:rw,size={tmpfs}g", "--shm-size", "256m",
            "--memory", f"{tmpfs + 2}g", "--cpu-shares", str(TEST_CPU_SHARES),
            "-e", "POSTGRES_USER=iirp", "-e", "POSTGRES_PASSWORD=" + password,
            "-e", "POSTGRES_DB=" + database,
            _postgres_image(), "postgres", "-c", "fsync=off", "-c", "synchronous_commit=off",
            "-c", "full_page_writes=off", "-c", "shared_buffers=256MB",
            "-c", f"max_connections={max(100, 30 * workers)}",
        ])
        for _ in range(120):
            ready = subprocess.run(
                ["docker", "exec", name + "-pg", "pg_isready", "-U", "iirp", "-d", database, "-h", "127.0.0.1"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise SystemExit("Temporary test PostgreSQL did not become ready")
        return run([
            "docker", "run", "--rm", "--name", name + "-tests", "--network", name,
            "--cpu-shares", str(TEST_CPU_SHARES),
            "--tmpfs", TEST_FILES, "--memory", f"{workers + 5}g",
            "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "sh",
            "-v", f"{ROOT}:/workspace", "-w", "/workspace",
            "-e", "PYTHONPATH=/workspace/backend", *BYTECODE_CACHE,
            "-e", "IIRP_RUNTIME_DIR=/tmp/iirp-check-runtime",
            "-e", "IIRP_MODE=development",
            "-e", "IIRP_PG_BIN=/usr/lib/postgresql/18/bin",
            "-e", f"IIRP_DATABASE_URL=postgresql+psycopg://iirp:{password}@{name}-pg:5432/{database}",
            "-e", "UV_PROJECT_ENVIRONMENT=/workspace/.tools/linux-python",
            "-e", "UV_CACHE_DIR=/workspace/.tools/linux-uv-cache",
            _app_image(),
            "-c", 'uv sync --frozen --no-editable >&2 && /workspace/.tools/linux-python/bin/python scripts/sync_extras.py >&2 && exec "$@"', "sh", *command,
        ])
    finally:
        subprocess.run(["docker", "rm", "-f", name + "-tests", name + "-pg"], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


def frontend(args, output=None, options=()):
    """Run ``args`` in the frontend's Node image, writing to ``output`` when given."""
    tools = ROOT / ".tools"
    tools.mkdir(exist_ok=True)
    image = (ROOT / "deploy/Dockerfile").read_text().splitlines()[0].split()[1]
    base = [
        "docker",
        "run",
        "--rm",
        *options,
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        "npm_config_cache=/workspace/.tools/linux-npm-cache",
        # A font package reports its use to its maker when installed under CI: never from here.
        "-e",
        "IBM_TELEMETRY_DISABLED=true",
        "-v",
        f"{ROOT}:/workspace",
        "-w",
        "/workspace/frontend",
        image,
    ]

    def run_node(command):
        if output is None:
            return run(base + command)
        return subprocess.run(base + command, cwd=ROOT, check=True, stdout=output, stderr=output)

    fingerprint = hashlib.sha256((ROOT / "frontend/package-lock.json").read_bytes()).hexdigest()
    marker = tools / "linux-frontend-lock"
    if (
        not (ROOT / "frontend/node_modules/.bin/vite").exists()
        or not marker.exists()
        or marker.read_text() != fingerprint
    ):
        # Install from the lock file alone: no audit or funding request to the registry.
        run_node(["npm", "ci", "--no-audit", "--no-fund"])
        marker.write_text(fingerprint)
    return run_node(args)


# In one container: starting one takes longer than some of the checks.
FRONTEND_CHECKS = ["sh", "-c", "npm run check:api && npm test && npm run build"]


@contextmanager
def frontend_checks():
    """The frontend's checks beside the backend tests: they need a minute of one or two of the
    CPUs the tests leave idle. Their output is printed when the block ends, so the two do not
    mix. Yields ``part of the check → its failure``, for the block to add its own; with any, the
    run fails at the end, naming them all."""
    failures = {}
    container = "iirp-check-" + secrets.token_hex(6) + "-frontend"

    def checks(output):
        try:
            frontend(FRONTEND_CHECKS, output,
                     ["--name", container, "--cpu-shares", str(TEST_CPU_SHARES)])
        except (subprocess.CalledProcessError, OSError) as failure:
            failures["frontend checks"] = failure

    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as output:
        thread = threading.Thread(target=checks, args=(output,), daemon=True)
        thread.start()
        try:
            yield failures
        except KeyboardInterrupt:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
            raise
        finally:
            thread.join()
            output.seek(0)
            print("Frontend checks (run beside the backend tests):", flush=True)
            for line in output:
                print(line, end="", flush=True)
    if failures:
        print(f"Failed: {', '.join(sorted(failures))}", flush=True)
        raise next(iter(failures.values()))


def check():
    """Every check of ./iirp check. The quick ones on their own come first."""
    python = "/workspace/.tools/linux-python/bin/"
    backend(["sh", "-c", f"{python}ruff check backend tests scripts migrations && "
             f"{python}python scripts/check_openapi.py"])
    with frontend_checks() as failures:
        try:
            backend_tests([])
        except subprocess.CalledProcessError as failure:
            failures["backend tests"] = failure


def main():
    commands = hook_commands()
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "init",
            "start",
            "stop",
            "status",
            "restart",
            "build",
            "check",
            "test",
            "e2e",
            "python",
            "lint",
            "frontend",
            "backup",
            "restore-verify",
            "restore",
            "backup-move",
            "guest-purge",
            *commands,
        ],
    )
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    created = args.action in ("init", "start", "restore") and create_env()
    if args.action in ("init", "start", "restart", "restore"):
        guest_password(env_path())
    selected = compose()
    if args.action in ("init", "start", "restart"):
        for hook in runtime_hooks():
            # Warnings about optional settings; they never stop the start.
            getattr(hook, "check_start", lambda _setting: None)(partial(env_setting, env_path()))
        build_runtime(selected)
        start_services(selected)
        address = subprocess.run(selected + ["port", "web", "18081"], cwd=ROOT, capture_output=True,
                                 text=True).stdout.strip()
        print(f"IIRP is running at http://{address or '127.0.0.1:18081'}")
        if created:
            print("Next: open it and add your SEC contact (name and e-mail) from the notice on the home "
                  "page. SEC requires it; Insider filings are not fetched until then.")
    elif args.action == "build":
        build_runtime(selected, args.args)
    elif args.action == "stop":
        run(selected + ["stop"])
    elif args.action == "status":
        run(selected + ["ps"])
    elif args.action in ("backup", "restore-verify"):
        command = "create" if args.action == "backup" else "verify"
        backup_script(selected, command, *args.args)
    elif args.action == "restore":
        restore(selected, args.args)
    elif args.action == "backup-move":
        backup_script(selected, "move", *args.args)
    elif args.action == "guest-purge":
        # Removes guests' expired sandboxes at once (--all: every guest's saved data).
        run(selected + ["exec", "-T", "web", "python", "-m", "iirp.guest", "purge", *args.args])
    elif args.action in commands:
        commands[args.action](selected, args.args)
    elif args.action == "python":
        backend(["/workspace/.tools/linux-python/bin/python", *args.args])
    elif args.action == "lint":
        backend(
            [
                "/workspace/.tools/linux-python/bin/ruff",
                *(args.args or ["check", "backend", "tests", "scripts", "migrations"]),
            ]
        )
    elif args.action == "frontend":
        frontend(args.args or ["npm", "run", "build"])
    elif args.action == "e2e":
        from e2e import docker

        # The arguments as given: the parser above drops a leading "--".
        remove_stale_networks()
        docker(_app_image(), _postgres_image(), frontend, sys.argv[sys.argv.index("e2e") + 1:])
    elif args.action == "test":
        backend_tests(args.args)
    else:
        check()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except FileNotFoundError as exc:
        if exc.filename != "docker":
            raise
        sys.exit("Docker is not installed (or not on PATH); ./iirp runs everything in it.")

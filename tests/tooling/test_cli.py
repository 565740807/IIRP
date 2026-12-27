"""Compose overrides must not accidentally select the existing installation."""

import json
import os
import signal
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from scripts import cli


@pytest.fixture
def isolated_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy/.env").write_text("synthetic-default-placeholder")
    (tmp_path / "private.env").write_text("synthetic-placeholder")
    for name in [
        "IIRP_COMPOSE_PROJECT",
        "IIRP_COMPOSE_ENV_FILE",
        "IIRP_HTTP_PORT",
        "IIRP_DB_NAME",
        "IIRP_APP_IMAGE",
        "IIRP_RESTORE_HOST_DIR",
        "IIRP_RESTORE_HOST_UID",
        "IIRP_RESTORE_HOST_GID",
        "IIRP_RESTORE_DEVICE",
        "IIRP_GUEST_PORT",
        "IIRP_GUEST_DB_PASSWORD",
        "IIRP_GUEST_PRINCIPAL_KEY",
        "IIRP_OWNER_LOGINS",
    ]:
        # Set first, so the value compose() exports is removed again afterwards.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return tmp_path


def test_existing_default_selection_kept(isolated_profile):
    command = cli.compose()
    assert command[:4] == ["docker", "compose", "-p", "iirp2"]
    assert str(isolated_profile / "deploy/.env") in command


def start(monkeypatch, restore_up=0):
    """Run ``./iirp start`` with Docker replaced: returns the checked commands (``run``) and the
    unchecked starts of restore-db; ``config --services`` answers with the usual services."""
    from types import SimpleNamespace

    events, calls = [], []

    def subprocess_run(args, *_args, **_kwargs):
        calls.append(args)
        if "--services" in args:
            names = ["postgres", "web", "worker"]
            names += ["web-guest"] * any("guest.yaml" in str(a) for a in args)
            return SimpleNamespace(stdout="\n".join(
                names + ["restore-db"] * any("restore-db.yaml" in str(a) for a in args)))
        return SimpleNamespace(stdout="", returncode=restore_up if "restore-db" in args else 0)

    monkeypatch.setattr(cli.sys, "argv", ["iirp", "start"])
    monkeypatch.setattr(cli, "_app_image", lambda: "synthetic:local")
    monkeypatch.setattr(cli, "run", lambda args: events.append(args))
    monkeypatch.setattr(cli.subprocess, "run", subprocess_run)
    cli.main()
    return events, [call for call in calls if call[-1] == "restore-db"]


@pytest.mark.parametrize("with_hook", [False, True])
def test_start_builds_the_selected_runtime_before_starting_services(isolated_profile, monkeypatch, with_hook):
    if with_hook:
        hook = isolated_profile / "scripts/extra/runtime.py"
        hook.parent.mkdir(parents=True)
        hook.write_text('from pathlib import Path\nCOMPOSE_FILES = (Path(__file__).with_name("compose.yaml"),)\n'
                        'def build(image, args):\n    assert image == "synthetic:local"\n    Path(__file__).with_name("built").touch()\n')
    events, restore = start(monkeypatch)
    up = events[-1]
    assert up[up.index("up"):] == ["up", "-d", "--no-build", "--wait", "postgres", "web", "worker"]
    # restore-db on its own afterwards, which does not decide whether the start succeeded.
    (restore_up,) = restore
    assert restore_up[restore_up.index("up"):] == [
        "up", "-d", "--no-build", "--wait", "--wait-timeout", "180", "restore-db"]
    if with_hook:
        assert str(hook.with_name("compose.yaml")) in up
        assert hook.with_name("built").is_file()
        assert len(events) == 1
    else:
        assert events[0][-2:] == ["build", "web"]


def test_an_unhealthy_restore_server_does_not_fail_the_start(isolated_profile, monkeypatch, capsys):
    events, restore = start(monkeypatch, restore_up=1)
    assert len(restore) == 1 and "postgres" in events[-1]
    assert "restore-db) is not healthy" in capsys.readouterr().err


def test_every_compose_action_creates_the_default_restore_directory(isolated_profile):
    import stat

    command = cli.compose()
    default = isolated_profile / "runtime/restore-check"
    assert default.is_dir() and stat.S_IMODE(default.stat().st_mode) == 0o700
    assert str(isolated_profile / "deploy/compose.restore-db.yaml") in command


def test_the_template_starts_the_restore_server(isolated_profile):
    # The template names the default directory: a new installation has it created.
    template = cli.Path(__file__).resolve().parents[2] / "deploy/.env.example"
    (isolated_profile / "deploy/.env").write_text(template.read_text())
    assert str(isolated_profile / "deploy/compose.restore-db.yaml") in cli.compose()
    assert (isolated_profile / "runtime/restore-check").is_dir()


def test_a_missing_configured_directory_leaves_only_the_restore_server_out(
        isolated_profile, monkeypatch, capsys):
    # A configured directory is never created: its disk may just not be mounted.
    missing = isolated_profile / "second-disk/IIRP/restore-db"
    (isolated_profile / "deploy/.env").write_text(
        f"IIRP_RESTORE_HOST_DIR={missing}\nIIRP_RESTORE_DEVICE=/dev/sdb\n")
    events, restore = start(monkeypatch)
    up = events[-1]
    assert up[up.index("up"):] == ["up", "-d", "--no-build", "--wait", "postgres", "web", "worker"]
    assert restore == [] and not any("restore-" in str(arg) for call in events for arg in call)
    assert not missing.exists() and not missing.parent.exists()
    assert capsys.readouterr().err.count("does not exist") == 1


def test_the_restore_server_runs_as_the_directory_owner(isolated_profile, monkeypatch):
    import os

    configured = isolated_profile / "restore"
    configured.mkdir()
    (isolated_profile / "deploy/.env").write_text("IIRP_RESTORE_HOST_DIR=../restore\n")
    assert cli.restore_directory(cli.env_path()) == configured
    cli.compose()
    assert os.environ["IIRP_RESTORE_HOST_UID"] == str(configured.stat().st_uid)
    assert os.environ["IIRP_RESTORE_HOST_GID"] == str(configured.stat().st_gid)
    (isolated_profile / "deploy/.env").write_text("IIRP_RESTORE_HOST_DIR=../restore\n"
                                                  "IIRP_RESTORE_HOST_UID=1234\n")
    monkeypatch.delenv("IIRP_RESTORE_HOST_UID")
    cli.compose()
    assert "IIRP_RESTORE_HOST_UID" not in os.environ


@pytest.mark.parametrize("device", ["", "/dev/sdb"])
def test_restore_rate_limits_follow_the_device_setting(isolated_profile, device):
    (isolated_profile / "deploy/.env").write_text(f"IIRP_RESTORE_DEVICE={device}\n")
    limits = str(isolated_profile / "deploy/compose.restore-limit.yaml")
    assert (limits in cli.compose()) == bool(device)


def test_the_guest_entry_starts_with_its_port_and_a_new_password(isolated_profile, monkeypatch):
    import os
    import stat

    env = isolated_profile / "deploy/.env"
    env.write_text("IIRP_DB_PASSWORD=synthetic\nIIRP_OWNER_LOGINS=owner@example.com\n"
                   "IIRP_GUEST_PORT=18082")
    env.chmod(0o640)
    events, _restore = start(monkeypatch)
    lines = env.read_text().splitlines()
    assert lines[:3] == ["IIRP_DB_PASSWORD=synthetic", "IIRP_OWNER_LOGINS=owner@example.com",
                         "IIRP_GUEST_PORT=18082"]
    (password,) = [line for line in lines if line.startswith("IIRP_GUEST_DB_PASSWORD=")]
    (key,) = [line for line in lines if line.startswith("IIRP_GUEST_PRINCIPAL_KEY=")]
    assert len(password.partition("=")[2]) >= 40 and stat.S_IMODE(env.stat().st_mode) == 0o600
    assert len(key.partition("=")[2]) >= 40 and key.partition("=")[2] != password.partition("=")[2]
    up = events[-1]
    assert str(isolated_profile / "deploy/compose.guest.yaml") in up and "web-guest" in up
    # A second start keeps the password.
    start(monkeypatch)
    assert env.read_text().splitlines() == lines
    assert "IIRP_GUEST_DB_PASSWORD" not in os.environ
    assert "IIRP_GUEST_PRINCIPAL_KEY" not in os.environ


def test_without_the_guest_port_its_container_is_removed(isolated_profile, monkeypatch):
    from types import SimpleNamespace

    removed = []
    (isolated_profile / "deploy/.env").write_text("IIRP_GUEST_DB_PASSWORD=synthetic\n")
    events, _restore = start(monkeypatch)
    assert not any("guest.yaml" in str(arg) for call in events for arg in call)
    monkeypatch.setattr(cli.subprocess, "run", lambda args, **_: removed.append(args)
                        or SimpleNamespace(stdout="postgres\nweb\nworker", returncode=0))
    cli.start_services(cli.compose())
    assert ["docker", "rm", "-f", "iirp2-web-guest-1"] in removed
    removed.clear()
    monkeypatch.setenv("IIRP_GUEST_PORT", "18082")
    monkeypatch.setenv("IIRP_OWNER_LOGINS", "owner@example.com")
    monkeypatch.setattr(cli.subprocess, "run", lambda args, **_: removed.append(args)
                        or SimpleNamespace(stdout="postgres\nweb\nweb-guest\nworker", returncode=0))
    cli.start_services(cli.compose())
    assert not any(call[:2] == ["docker", "rm"] for call in removed)


@pytest.mark.parametrize("logins", ["", " , "])
def test_the_guest_entry_stays_off_without_the_owners_logins(isolated_profile, monkeypatch,
                                                              capsys, logins):
    """Without IIRP_OWNER_LOGINS the owner's page would not refuse guests who reach it."""
    from types import SimpleNamespace

    monkeypatch.setattr(cli, "_WARNED", set())
    env = isolated_profile / "deploy/.env"
    env.write_text("IIRP_DB_PASSWORD=synthetic\nIIRP_GUEST_PORT=18082\n"
                   f"IIRP_OWNER_LOGINS={logins}\n")
    removed = []
    events, _restore = start(monkeypatch)
    assert not any("guest.yaml" in str(arg) for call in events for arg in call)
    assert "web-guest" not in events[-1] and "web" in events[-1]
    assert "IIRP_GUEST_DB_PASSWORD" not in env.read_text()
    assert "IIRP_GUEST_PRINCIPAL_KEY" not in env.read_text()
    warning = capsys.readouterr().err
    assert warning.count("IIRP_OWNER_LOGINS is empty, so the guest entry is not started") == 1
    # A guest container still running from before is removed.
    monkeypatch.setattr(cli.subprocess, "run", lambda args, **_: removed.append(args)
                        or SimpleNamespace(stdout="postgres\nweb\nworker", returncode=0))
    cli.start_services(cli.compose())
    assert ["docker", "rm", "-f", "iirp2-web-guest-1"] in removed


@pytest.mark.parametrize("port", ["18081", "80", "guest"])
def test_a_guest_port_that_cannot_work_is_refused(isolated_profile, port):
    (isolated_profile / "deploy/.env").write_text(f"IIRP_GUEST_PORT={port}\n")
    with pytest.raises(SystemExit, match="IIRP_GUEST_PORT"):
        cli.compose()


def test_runtime_owner_commands_become_actions(isolated_profile, monkeypatch):
    hook = isolated_profile / "scripts/extra/runtime.py"
    hook.parent.mkdir(parents=True)
    hook.write_text("COMPOSE_FILES = ()\nCALLS = []\n"
                    "COMMANDS = {'extra': lambda selected, args: CALLS.append((selected[:4], args))}\n")
    monkeypatch.setattr(cli.sys, "argv", ["iirp", "extra", "--flag"])
    calls = []
    real = cli.runtime_hooks

    def hooks():
        found = real()
        found[0].CALLS = calls
        return found

    monkeypatch.setattr(cli, "runtime_hooks", hooks)
    cli.main()
    assert calls == [(["docker", "compose", "-p", "iirp2"], ["--flag"])]
    monkeypatch.setattr(cli.sys, "argv", ["iirp", "unknown"])
    with pytest.raises(SystemExit):
        cli.main()


@pytest.mark.parametrize("value", ["", "/srv/extra"])
def test_runtime_owner_optional_mounts_follow_their_setting(isolated_profile, monkeypatch, value):
    from types import SimpleNamespace

    hook = isolated_profile / "scripts/extra/runtime.py"
    hook.parent.mkdir(parents=True)
    hook.write_text("from pathlib import Path\nCOMPOSE_FILES = ()\nCHECKED = []\n"
                    "OPTIONAL_COMPOSE_FILES = {'IIRP_EXTRA_HOST_DIR': Path(__file__).with_name('extra.yaml')}\n"
                    "def check_start(setting):\n    CHECKED.append(setting('IIRP_EXTRA_HOST_DIR'))\n"
                    "def build(image, args):\n    pass\n")
    (isolated_profile / "deploy/.env").write_text(f"IIRP_EXTRA_HOST_DIR={value}\n")
    monkeypatch.delenv("IIRP_EXTRA_HOST_DIR", raising=False)
    checked, real = [], cli.runtime_hooks

    def hooks():
        found = real()
        found[0].CHECKED = checked
        return found

    monkeypatch.setattr(cli, "runtime_hooks", hooks)
    assert (str(hook.with_name("extra.yaml")) in cli.compose()) is bool(value)
    events = []
    monkeypatch.setattr(cli.sys, "argv", ["iirp", "start"])
    monkeypatch.setattr(cli, "_app_image", lambda: "synthetic:local")
    monkeypatch.setattr(cli, "run", lambda args: events.append(args))
    monkeypatch.setattr(cli.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(stdout=""))
    cli.main()
    assert checked == [value]


def profile(monkeypatch):
    for key, value in {
        "IIRP_COMPOSE_PROJECT": "iirp-h-test",
        "IIRP_COMPOSE_ENV_FILE": "private.env",
        "IIRP_HTTP_PORT": "18897",
        "IIRP_DB_NAME": "iirp_v1_test_h",
    }.items():
        monkeypatch.setenv(key, value)


def test_isolated_project_owns_distinct_image_and_profile(isolated_profile, monkeypatch):
    import os

    profile(monkeypatch)
    monkeypatch.setenv("IIRP_APP_IMAGE", "original-image:must-not-touch")
    command = cli.compose()
    assert command[3] == "iirp-h-test"
    assert str(isolated_profile / "private.env") in command
    assert os.environ["IIRP_APP_IMAGE"] == "iirp-h-test-app:local"


@pytest.mark.parametrize(
    "key,value",
    [
        ("IIRP_COMPOSE_PROJECT", "../iirp2"),
        ("IIRP_COMPOSE_ENV_FILE", "deploy/.env"),
        ("IIRP_HTTP_PORT", "18081"),
        ("IIRP_HTTP_PORT", "1"),
        ("IIRP_HTTP_PORT", ""),
        ("IIRP_DB_NAME", "iirp_v1"),
    ],
)
def test_partial_or_unsafe_overrides_refused_before_docker(
    isolated_profile, monkeypatch, key, value
):
    profile(monkeypatch)
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        cli.compose()


def test_backend_tests_use_a_throwaway_tmpfs_postgres_and_remove_it(isolated_profile, monkeypatch):
    (isolated_profile / "deploy/compose.yaml").write_text(
        "services:\n  postgres:\n    image: postgres:18.6-bookworm@sha256:" + "0" * 64 + "\n")
    monkeypatch.setattr(cli, "_app_image", lambda: "iirp-v1-app:synthetic")
    commands, cleanup = [], []
    monkeypatch.setattr(cli, "run", lambda args: commands.append([str(a) for a in args]))

    def fake_subprocess(args, **_kwargs):
        cleanup.append(args)
        return type("Done", (), {"returncode": 0, "stdout": ""})()

    monkeypatch.setattr(cli.subprocess, "run", fake_subprocess)
    cli.isolated_tests(["python", "-m", "pytest"])
    network = commands[0][-1]
    assert commands[0][:3] == ["docker", "network", "create"]
    server = commands[1]
    assert "--tmpfs" in server and server[server.index("--tmpfs") + 1].startswith("/var/lib/postgresql")
    assert server[server.index("--network") + 1] == network
    tests = commands[2]
    assert tests[tests.index("--network") + 1] == network
    url = next(value for value in tests if value.startswith("IIRP_DATABASE_URL="))
    assert f"@{network}-pg:5432/iirp_v1_test_check" in url
    # Never the Compose project's database service or network.
    assert not any("compose" in part for command in commands for part in command)
    assert tests[tests.index("--name") + 1] == network + "-tests"
    assert ["docker", "rm", "-f", network + "-tests", network + "-pg"] in cleanup
    assert ["docker", "network", "rm", network] in cleanup


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_stopped_run_removes_its_containers(isolated_profile, monkeypatch, number):
    monkeypatch.setattr(cli, "_postgres_image", lambda: "postgres:synthetic")
    monkeypatch.setattr(cli, "_app_image", lambda: "iirp-v1-app:synthetic")
    before, cleanup = signal.getsignal(number), []

    def fake_run(args):
        if "--entrypoint" in args:  # the test container runs
            os.kill(os.getpid(), number)
            time.sleep(5)

    def fake_subprocess(args, **_kwargs):
        cleanup.append(args)
        return type("Done", (), {"returncode": 0, "stdout": ""})()

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli.subprocess, "run", fake_subprocess)
    with pytest.raises(KeyboardInterrupt):
        cli.isolated_tests(["python", "-m", "pytest"])
    assert [command[:3] for command in cleanup[-2:]] == [
        ["docker", "rm", "-f"], ["docker", "network", "rm"]]
    assert signal.getsignal(number) == before


def test_only_day_old_empty_test_networks_are_removed(monkeypatch):
    def network(name, hours, containers=()):
        created = datetime.now(timezone.utc) - timedelta(hours=hours)
        return {"Name": name, "Created": created.isoformat(), "Containers": dict.fromkeys(containers)}

    networks = [network("iirp-check-" + "a" * 12, 25), network("iirp-e2e-" + "b" * 12, 25),
                network("iirp-check-" + "c" * 12, 23), network("iirp-e2e-" + "d" * 12, 99, ["x"]),
                network("iirp2_default", 99), network("iirp-check-mine", 99),
                network("other-iirp-check-" + "e" * 12, 99), network("iirp-publish_default", 99)]
    removed = []

    def docker(args, **_kwargs):
        if args[:3] == ["docker", "network", "ls"]:
            out = "\n".join(item["Name"] for item in networks)
        elif args[:3] == ["docker", "network", "inspect"]:
            assert all(cli.TEST_NETWORK.fullmatch(name) for name in args[3:])
            out = json.dumps([item for item in networks if item["Name"] in args[3:]])
        else:
            assert args[:3] == ["docker", "network", "rm"]
            out = removed.append(args[3]) or ""
        return type("Done", (), {"returncode": 0, "stdout": out})()

    monkeypatch.setattr(cli.subprocess, "run", docker)
    cli.remove_stale_networks()
    assert removed == ["iirp-check-" + "a" * 12, "iirp-e2e-" + "b" * 12]


@pytest.mark.parametrize("broken", ["", "frontend", "tests", "frontend tests"])
def test_check_runs_the_frontend_beside_the_tests_and_fails_with_either(
        monkeypatch, capfd, broken):
    steps, beside = [], threading.Event()
    failure = subprocess.CalledProcessError(3, "synthetic")
    monkeypatch.setattr(cli, "backend", lambda command: steps.append(command[-1]))

    def frontend(args, output=None, options=()):
        steps.append(" ".join(args))
        if output:
            output.write("result of " + " ".join(args) + "\n")
            beside.set()
            if "frontend" in broken:
                raise failure

    def tests(_args):
        assert beside.wait(10)  # already running
        print("tests' output")
        if "tests" in broken:
            raise failure

    monkeypatch.setattr(cli, "frontend", frontend)
    monkeypatch.setattr(cli, "backend_tests", tests)
    if broken:
        with pytest.raises(subprocess.CalledProcessError) as raised:
            cli.check()
        assert raised.value is failure
    else:
        cli.check()
    assert "ruff check backend tests scripts migrations" in steps[0]
    assert "scripts/check_openapi.py" in steps[0]
    assert steps[1:] == ["sh -c npm run check:api && npm test && npm run build"]
    # The two outputs do not mix: the frontend's follows, also after failed tests.
    out = capfd.readouterr().out
    failed = {"": [], "frontend": ["Failed: frontend checks"], "tests": ["Failed: backend tests"],
              "frontend tests": ["Failed: backend tests, frontend checks"]}[broken]
    assert [line for line in out.splitlines() if line.startswith("Failed")] == failed
    assert out.index("tests' output") < out.index("result of sh -c npm run check:api")


def test_the_whole_suite_runs_on_workers_the_cpus_and_memory_allow(monkeypatch):
    monkeypatch.delenv("IIRP_TEST_WORKERS", raising=False)
    monkeypatch.setattr(cli.os, "sched_getaffinity", lambda _pid: set(range(20)), raising=False)

    def memory(workers):
        monkeypatch.setattr(cli, "available_memory",
                            lambda: cli.TEST_MEMORY_RESERVE + workers * cli.TEST_WORKER_MEMORY)

    memory(30)
    assert cli.parallel_workers([]) == cli.TEST_WORKERS_MAX == 8
    memory(5.5)
    assert cli.parallel_workers([]) == 5
    memory(-1)
    assert cli.parallel_workers([]) == 1
    memory(30)
    monkeypatch.setattr(cli.os, "sched_getaffinity", lambda _pid: set(range(6)), raising=False)
    assert cli.parallel_workers([]) == 4
    # A part of the suite runs in one process unless asked otherwise.
    assert cli.parallel_workers(["tests/sec"]) == 1
    monkeypatch.setenv("IIRP_TEST_WORKERS", "3")
    assert cli.parallel_workers(["tests/sec"]) == 3
    for value in ("0", "many"):
        monkeypatch.setenv("IIRP_TEST_WORKERS", value)
        with pytest.raises(SystemExit):
            cli.parallel_workers([])


def test_parallel_workers_reach_pytest_and_the_test_server(isolated_profile, monkeypatch):
    isolated_tests, calls = cli.isolated_tests, []
    monkeypatch.setattr(cli, "isolated_tests",
                        lambda command, workers=1: calls.append((command, workers)))
    monkeypatch.setenv("IIRP_TEST_WORKERS", "9")
    cli.backend_tests([])
    # The whole suite: the tests marked alone run afterwards in one process.
    command, workers = calls[-1]
    assert workers == 9 and command[:4] == ["env", "WORKERS=9", "sh", "-c"]
    assert '"$@" -n "$WORKERS" -m "not alone"' in command[4] and '"$@" -m alone' in command[4]
    assert command[-3:] == ["pytest", "tests", "-q"]
    cli.backend_tests(["tests/sec"])
    assert calls[-1] == ([*command[6:-2], "tests/sec", "-n", "9"], 9)
    monkeypatch.setenv("IIRP_TEST_WORKERS", "1")
    cli.backend_tests(["tests/sec"])
    assert calls[-1] == ([*command[6:-2], "tests/sec"], 1)

    (isolated_profile / "deploy/compose.yaml").write_text(
        "services:\n  postgres:\n    image: postgres:18.6-bookworm@sha256:" + "0" * 64 + "\n")
    monkeypatch.setattr(cli, "_app_image", lambda: "iirp-v1-app:synthetic")
    commands = []
    monkeypatch.setattr(cli, "run", lambda args: commands.append([str(a) for a in args]))
    monkeypatch.setattr(cli.subprocess, "run", lambda *_args, **_kwargs: type(
        "Done", (), {"returncode": 0, "stdout": ""})())
    isolated_tests(["python", "-m", "pytest"], 9)
    server, tests = commands[1], commands[2]
    assert "/var/lib/postgresql:rw,size=6g" in server and "max_connections=270" in server
    # Both yield the CPU to the running instance under contention.
    for command in (server, tests):
        assert command[command.index("--cpu-shares") + 1] == str(cli.TEST_CPU_SHARES)


def test_frontend_install_sends_no_audit_or_funding_request(isolated_profile, monkeypatch):
    (isolated_profile / "deploy/Dockerfile").write_text("FROM node:synthetic AS frontend\n")
    (isolated_profile / "frontend").mkdir()
    (isolated_profile / "frontend/package-lock.json").write_text("{}")
    commands = []
    monkeypatch.setattr(cli, "run", lambda args: commands.append(args))
    cli.frontend(["npm", "run", "build"])
    # A new tree installs first, from the lock file alone; the command follows.
    assert commands[0][-4:] == ["npm", "ci", "--no-audit", "--no-fund"]
    assert commands[1][-3:] == ["npm", "run", "build"]


def no_volume(monkeypatch, exists=False, answers=True):
    """Docker answers, or not, and has the project's database volume, or not."""
    def docker(args, **_kwargs):
        found = answers and (args[:2] == ["docker", "version"] or exists)
        return type("Done", (), {"returncode": 0 if found else 1})()

    monkeypatch.setattr(cli.subprocess, "run", docker)


def test_first_start_creates_private_env_from_template(isolated_profile, monkeypatch, capsys):
    import shutil
    import stat

    shutil.copy(cli.Path(__file__).resolve().parents[2] / "deploy/.env.example",
                isolated_profile / "deploy/.env.example")
    (isolated_profile / "deploy/.env").unlink()
    no_volume(monkeypatch)
    assert cli.create_env() is True
    created = isolated_profile / "deploy/.env"
    assert stat.S_IMODE(created.stat().st_mode) == 0o600
    values = dict(line.split("=", 1) for line in created.read_text().splitlines()
                  if line and not line.startswith("#"))
    assert len(values["IIRP_DB_PASSWORD"]) >= 40 and "REPLACE" not in values["IIRP_DB_PASSWORD"]
    assert values["IIRP_SEC_USER_AGENT"] == ""
    # The password is never printed.
    assert values["IIRP_DB_PASSWORD"] not in capsys.readouterr().out
    first = created.read_text()
    assert cli.create_env() is False and created.read_text() == first


def test_isolated_project_creates_its_own_env_file(isolated_profile, monkeypatch):
    (isolated_profile / "deploy/.env.example").write_text("IIRP_DB_PASSWORD=REPLACE_WITH_PRIVATE_URL_SAFE_PASSWORD\n")
    profile(monkeypatch)
    monkeypatch.setenv("IIRP_COMPOSE_ENV_FILE", "clone/private.env")
    no_volume(monkeypatch)
    assert cli.create_env() is True
    assert (isolated_profile / "clone/private.env").is_file()
    assert (isolated_profile / "deploy/.env").read_text() == "synthetic-default-placeholder"


def test_missing_env_with_existing_database_volume_is_refused(isolated_profile, monkeypatch):
    (isolated_profile / "deploy/.env.example").write_text("IIRP_DB_PASSWORD=REPLACE_WITH_PRIVATE_URL_SAFE_PASSWORD\n")
    (isolated_profile / "deploy/.env").unlink()
    no_volume(monkeypatch, exists=True)
    with pytest.raises(SystemExit):
        cli.create_env()
    assert not (isolated_profile / "deploy/.env").exists()


def test_no_password_is_made_while_docker_does_not_answer(isolated_profile, monkeypatch):
    # The volume may exist: with a new password its database could not be opened.
    (isolated_profile / "deploy/.env.example").write_text("IIRP_DB_PASSWORD=REPLACE_WITH_PRIVATE_URL_SAFE_PASSWORD\n")
    (isolated_profile / "deploy/.env").unlink()
    no_volume(monkeypatch, exists=True, answers=False)
    with pytest.raises(SystemExit, match="Docker does not answer"):
        cli.create_env()
    assert not (isolated_profile / "deploy/.env").exists()


def test_a_configuration_cut_short_is_not_kept(isolated_profile, monkeypatch):
    (isolated_profile / "deploy/.env.example").write_text("IIRP_DB_PASSWORD=REPLACE_WITH_PRIVATE_URL_SAFE_PASSWORD\n")
    (isolated_profile / "deploy/.env").unlink()
    no_volume(monkeypatch)
    with monkeypatch.context() as patched:
        def full(_descriptor):
            raise OSError(28, "No space left on device")

        patched.setattr(cli.os, "fsync", full)
        with pytest.raises(OSError):
            cli.create_env()
    assert [path.name for path in (isolated_profile / "deploy").glob(".env*")] == [".env.example"]
    assert cli.create_env() is True


@pytest.mark.parametrize("database", ["iirp_v1", "postgres", "iirp_v1_test_", "iirp_v1_test_a-b"])
def test_browser_fixture_writer_refuses_non_test_databases(monkeypatch, database):
    from types import SimpleNamespace

    from scripts import e2e_data

    monkeypatch.setattr(e2e_data, "settings", lambda: SimpleNamespace(
        database_url=f"postgresql+psycopg://synthetic@localhost/{database}"))
    with pytest.raises(SystemExit, match="iirp_v1_test_"):
        e2e_data.require_test_database()


def test_browser_artifacts_cannot_enter_repository(tmp_path, monkeypatch):
    from scripts import e2e

    monkeypatch.setattr(e2e, "ROOT", tmp_path)
    monkeypatch.setenv("IIRP_E2E_OUTPUT_DIR", str(tmp_path / "artifacts"))
    with pytest.raises(SystemExit, match="outside"):
        e2e.output_directory()


def test_browser_fixture_writer_refuses_an_installation_database_server(monkeypatch):
    from types import SimpleNamespace

    from scripts import e2e_data

    monkeypatch.setattr(e2e_data, "settings", lambda: SimpleNamespace(
        database_url="postgresql+psycopg://synthetic@postgres/iirp_v1_test_e2e"))
    with pytest.raises(SystemExit, match="iirp_v1_test_"):
        e2e_data.require_test_database()


def test_browser_failure_keeps_logs_and_removes_the_whole_temporary_stack(
    tmp_path, monkeypatch, capsys,
):
    from types import SimpleNamespace

    from scripts import e2e

    root = tmp_path / "checkout"
    (root / "deploy").mkdir(parents=True)
    (root / "deploy/playwright-image.txt").write_text("synthetic-playwright@sha256:" + "0" * 64)
    output = tmp_path / "evidence"
    output.mkdir()
    monkeypatch.setattr(e2e, "ROOT", root)
    monkeypatch.setattr(e2e, "CLOCKS", {"intraday": "2026-10-09T15:00:00+00:00",
                                        "weekend": "2026-10-10T16:00:00+00:00"})
    monkeypatch.setattr(e2e, "output_directory", lambda: output)
    monkeypatch.setattr(e2e.signal, "signal", lambda *_args: None)
    commands, cleanup = [], []

    monkeypatch.setattr(e2e, "BATCH_TESTS", 2)
    monkeypatch.delenv("IIRP_E2E_WORKERS", raising=False)
    monkeypatch.setenv("IIRP_E2E_CLOCKS", "1")

    def fake_run(command, **_kwargs):
        commands.append(command)
        scenario = next((path.name for path in output.iterdir()
                         if f"{path}:/e2e-output" in command), None)
        if any(part.endswith("-browser") for part in command) and "--list" in command[-1]:
            (output / scenario / "suite.json").write_text(json.dumps(report([None] * 3)))
        elif any(part.endswith("-browser") for part in command):
            batch = command[-1].split("IIRP_E2E_BATCH=")[1].split()[0]
            if scenario == "intraday" and batch == "1":
                raise subprocess.CalledProcessError(1, command)
            statuses = ["expected"] * (2 if batch == "1" else 1)
            (output / scenario / f"results-{batch}.json").write_text(json.dumps(report(statuses)))
        elif "-web" in " ".join(command):
            (output / scenario / "fixtures.json").write_text("{}")

    def fake_subprocess(command, **_kwargs):
        cleanup.append(command)
        return SimpleNamespace(returncode=0, stdout="true")

    monkeypatch.setattr(e2e, "run", fake_run)
    monkeypatch.setattr(e2e.subprocess, "run", fake_subprocess)
    with pytest.raises(SystemExit) as exit:
        e2e.docker("synthetic-app", "synthetic-pg", lambda _args: None)
    assert exit.value.code == 1
    # Each clock lists its suite on its stack; three tests make two batches. A failed batch does
    # not stop the next batch, and a failed clock does not stop the next clock.
    browsers = [command[-1] for command in commands
                if any(part.endswith("-browser") for part in command)]
    assert [command.split("playwright test")[1] for command in browsers] == [
        " --list --reporter=json", " e2e/performance.spec.ts --project=en --workers=1",
        " --shard=1/2", " --shard=2/2", " --list --reporter=json", " --shard=1/2", " --shard=2/2"]
    webs = [command for command in commands if f"{command[-1]}".startswith("exec ")]
    assert len(webs) == 2
    summary = capsys.readouterr().out
    assert "E2E intraday batch 1/2: no report in 0m 00s\n" in summary
    assert "E2E intraday batch 2/2: 1 passed, 0 failed, 0 skipped, 0 did not run" in summary
    assert ("intraday     1 passed, 0 failed, 0 skipped, 0 did not run in 0m 00s — "
            "batch 1/2: exit status 1; batch 1/2: no report\n") in summary
    assert "weekend      3 passed, 0 failed, 0 skipped, 0 did not run in 0m 00s\n" in summary
    network_command = next(command for command in commands if command[:3] == ["docker", "network", "create"])
    name = network_command[-1]
    assert "--internal" in network_command
    postgres = next(command for command in commands if name + "-intraday-pg" in command)
    assert "--tmpfs" in postgres and "POSTGRES_DB=iirp_v1_test_e2e" in postgres
    assert not any(part in ("compose", "-p", "--publish") for command in commands for part in command)
    for scenario in ["intraday", "weekend"]:
        for suffix in ["browser", "web", "pg"]:
            assert ["docker", "rm", "-f", f"{name}-{scenario}-{suffix}"] in cleanup
    assert ["docker", "network", "rm", name] in cleanup
    assert (output / "intraday/web.log").is_file()
    # Four browsers at once unless IIRP_E2E_WORKERS says otherwise, with room in /dev/shm.
    for command in commands:
        if any(part.endswith("-browser") for part in command):
            assert "IIRP_E2E_WORKERS=4" in command
            assert command[command.index("--shm-size") + 1] == "2g"


def test_a_clocks_web_process_ends_with_all_it_started():
    import sys

    from scripts import e2e

    # Like a web process that open connections keep from stopping, with its guest process.
    script = ("import signal, subprocess, sys, time\n"
              "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
              "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
              "print('started', flush=True)\n"
              "time.sleep(120)\n")
    child = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True,
                             start_new_session=True)
    assert child.stdout.readline() == "started\n"
    e2e.end_group(child, patience=0.2)
    assert child.returncode == -signal.SIGKILL
    # Both held the pipe: it ends only when the second one is gone too.
    assert child.stdout.read() == ""
    child.stdout.close()


def test_clocks_run_together_as_far_as_the_machine_allows(monkeypatch):
    from scripts import e2e

    monkeypatch.delenv("IIRP_E2E_CLOCKS", raising=False)
    monkeypatch.setattr(e2e.os, "cpu_count", lambda: 20)

    def room(clocks):
        return e2e.MEMORY_RESERVE + int(clocks * e2e.CLOCK_MEMORY)

    assert [e2e.clocks_at_once(3, room(count)) for count in (-1, 0.5, 1, 2.9, 3, 9)] == [
        1, 1, 1, 2, 3, 3]
    assert e2e.clocks_at_once(1, room(9)) == 1
    monkeypatch.setattr(e2e.os, "cpu_count", lambda: 4)
    assert e2e.clocks_at_once(3, room(9)) == 1
    monkeypatch.setenv("IIRP_E2E_CLOCKS", "2")
    assert e2e.clocks_at_once(3, 0) == 2 and e2e.clocks_at_once(1, 0) == 1
    for value in ("0", "all"):
        monkeypatch.setenv("IIRP_E2E_CLOCKS", value)
        with pytest.raises(SystemExit):
            e2e.clocks_at_once(3, 0)


def test_the_other_clocks_wait_for_the_measurement_on_a_quiet_machine():
    from scripts import e2e

    events, together = [], threading.Barrier(3, timeout=10)

    def one_clock(result, name, measured):
        events.append(name)
        if name == "intraday":
            time.sleep(0.2)
            events.append("measured")
            measured()
        together.wait()  # all three run at once after it
        result["counts"] = {**dict.fromkeys(e2e.COUNTS, 0), "passed": 1}

    runs = e2e.run_clocks(list(e2e.CLOCKS), 3, one_clock, lambda: None)
    assert events[:2] == ["intraday", "measured"] and len(events) == 4
    assert list(runs) == list(e2e.CLOCKS) and not any(run["error"] for run in runs.values())

    # A clock that ends before measuring does not hold the others up; nor does its absence.
    def failing(result, name, _measured):
        if name == "intraday":
            raise RuntimeError("no web")
        result["counts"] = {**dict.fromkeys(e2e.COUNTS, 0), "passed": 1}

    # Nor does any clock wait in a narrowed run, which measures nothing.
    beside = threading.Barrier(2, timeout=10)
    e2e.run_clocks(["intraday", "weekend"], 2, lambda *_args: beside.wait(), lambda: None,
                   measuring=False)
    assert not beside.broken

    runs = e2e.run_clocks(["intraday", "weekend"], 2, failing, lambda: None)
    assert [run["error"] for run in runs.values()] == ["no web", None]
    assert not e2e.run_clocks(["weekend"], 1, failing, lambda: None)["weekend"]["error"]


def test_an_interrupted_browser_run_stops_its_clocks():
    from scripts import e2e

    started, stopped = threading.Event(), threading.Event()

    def one_clock(_result, _name, measured):
        measured()
        started.set()
        assert stopped.wait(10)
        raise RuntimeError("stopped")

    def interrupt():
        started.wait(10)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=interrupt).start()
    with pytest.raises(KeyboardInterrupt):
        e2e.run_clocks(list(e2e.CLOCKS), 3, one_clock, stopped.set)


def test_a_clocks_output_carries_its_name(capfd, tmp_path):
    from scripts import e2e

    command = ["sh", "-c", "echo one; echo two >&2; exit 4"]
    with pytest.raises(subprocess.CalledProcessError) as failed:
        e2e.run(command, "weekend", cwd=tmp_path)
    assert failed.value.returncode == 4
    assert capfd.readouterr().out == "[weekend] one\n[weekend] two\n"


def test_browser_workers_follow_the_setting(monkeypatch):
    from scripts import e2e

    monkeypatch.delenv("IIRP_E2E_WORKERS", raising=False)
    assert e2e.browser_workers() == e2e.WORKERS == 4
    monkeypatch.setenv("IIRP_E2E_WORKERS", "6")
    assert e2e.browser_workers() == 6
    for value in ("0", "four"):
        monkeypatch.setenv("IIRP_E2E_WORKERS", value)
        with pytest.raises(SystemExit):
            e2e.browser_workers()


def report(statuses):
    """A Playwright JSON report with one test per status; None stands for a test that did not run."""
    tests = [{"status": "skipped" if status is None else status,
              "results": [] if status is None else [{"status": status}]} for status in statuses]
    return {"suites": [{"specs": [], "suites": [{"specs": [{"tests": tests[:1]}],
                                                  "suites": []}]},
                       {"specs": [{"tests": tests[1:]}]}]}


def test_browser_run_options():
    from scripts import e2e

    assert e2e.parse([]).clocks == ["intraday", "after-close", "weekend"]
    options = e2e.parse(["--clock", "weekend", "--clock", "after-close", "--", "--grep", "a b"])
    assert options.clocks == ["after-close", "weekend"]
    assert options.playwright == ["--grep", "a b"]
    with pytest.raises(SystemExit):
        e2e.parse(["--clock", "evening"])
    # The full suite measures performance first on the intraday clock, once and uncounted, then
    # runs every shard of the listed tests; a narrowed run is one run without either.
    intraday = e2e.browser_steps("intraday", total=2 * e2e.BATCH_TESTS + 1)
    assert [step.name for step in intraday] == ["performance", "batch 1/3", "batch 2/3", "batch 3/3"]
    assert "performance.spec.ts" in intraday[0].command and not intraday[0].counted
    assert [step.command.rsplit(" ", 1)[1] for step in intraday[1:]] == [
        "--shard=1/3", "--shard=2/3", "--shard=3/3"]
    assert all("IIRP_E2E_SKIP_PERFORMANCE=1" in step.command for step in intraday[1:])
    reports = [step.report for step in intraday]
    assert reports == ["results-performance.json", "results-1.json", "results-2.json",
                       "results-3.json"]
    assert all(f"IIRP_E2E_BATCH={report[8:-5]} " in step.command
               for step, report in zip(intraday, reports))
    assert [step.name for step in e2e.browser_steps("after-close", total=e2e.BATCH_TESTS)] == [
        "batch 1/1"]
    narrowed = e2e.browser_steps("intraday", ["--grep", "a b"], total=5000)
    assert [(step.report, step.counted) for step in narrowed] == [("results.json", True)]
    assert narrowed[0].command.endswith("playwright test --grep 'a b'")
    assert "IIRP_E2E_BATCH" not in narrowed[0].command


def test_browser_batches_cover_the_suite_within_their_size():
    from scripts import e2e

    for total in [0, 1, e2e.BATCH_TESTS, e2e.BATCH_TESTS + 1, 3 * e2e.BATCH_TESTS, 3001]:
        shards = e2e.batch_count(total)
        assert shards * e2e.BATCH_TESTS >= total and (shards - 1) * e2e.BATCH_TESTS < max(total, 1)
        steps = e2e.browser_steps("weekend", total=total)
        # Every shard of the same total, each once: Playwright splits the tests into consecutive,
        # disjoint slices that together hold every listed test.
        assert [step.command.rsplit("--shard=", 1)[1] for step in steps] == [
            f"{index}/{shards}" for index in range(1, shards + 1)]
        assert len({step.report for step in steps}) == shards


def test_browser_batches_add_up_and_fail_on_any_gap(tmp_path, capsys):
    import subprocess

    from scripts import e2e

    steps = e2e.browser_steps("intraday", total=2 * e2e.BATCH_TESTS)
    reports = {"results-performance.json": ["expected"],
               "results-1.json": ["expected", "skipped", "expected"],
               "results-2.json": ["flaky", "expected"]}

    def launch(command):
        for name, statuses in reports.items():
            if f"IIRP_E2E_BATCH={name[8:-5]} " in command:
                (tmp_path / name).write_text(json.dumps(report(statuses)))

    runs = {}
    with e2e.recorded(runs, "intraday") as result:
        e2e.run_steps(result, "intraday", steps, tmp_path, launch, total=5)
    # The measurement is reported but not counted; the summary adds the batches up.
    assert runs["intraday"]["counts"] == {"passed": 4, "failed": 0, "skipped": 1, "did not run": 0}
    assert runs["intraday"]["error"] is None
    assert "E2E intraday performance: 1 passed" in capsys.readouterr().out

    # Batches that report fewer tests than were listed fail, as does a test that did not run.
    with e2e.recorded(runs, "after-close") as result:
        e2e.run_steps(result, "after-close", steps, tmp_path, launch, total=6)
    assert runs["after-close"]["error"] == "batches reported 5 of 6 listed tests"
    reports["results-2.json"] = ["expected", None]
    with e2e.recorded(runs, "weekend") as result:
        e2e.run_steps(result, "weekend", steps, tmp_path, launch, total=5)
    assert runs["weekend"]["counts"]["did not run"] == 1
    assert runs["weekend"]["error"] == "incomplete report"

    # A failed batch is reported and the later batches still run.
    launched = []
    reports["results-1.json"] = ["expected", "unexpected", "expected"]
    reports["results-2.json"] = ["flaky", "expected"]

    def failing(command):
        launched.append(command)
        launch(command)
        if "--shard=1/" in command:
            raise subprocess.CalledProcessError(1, command)
    with e2e.recorded(runs, "intraday") as result:
        e2e.run_steps(result, "intraday", steps, tmp_path, failing, total=5)
    assert len(launched) == 3
    assert runs["intraday"]["error"] == "batch 1/2: exit status 1"
    capsys.readouterr()
    with pytest.raises(SystemExit) as exit:
        e2e.summarize(runs)
    assert exit.value.code == 1
    assert ("  intraday     4 passed, 1 failed, 0 skipped, 0 did not run in 0m 00s — "
            "batch 1/2: exit status 1\n") in capsys.readouterr().out


def test_browser_suite_is_listed_on_each_clock(tmp_path, capsys):
    from scripts import e2e

    commands = []

    def launch(command):
        commands.append(command)
        if "--list" in command:
            (tmp_path / "suite.json").write_text(json.dumps(report([None] * 601)))
        else:
            batch = command.split("IIRP_E2E_BATCH=")[1].split()[0]
            (tmp_path / f"results-{batch}.json").write_text(json.dumps(report(
                ["expected"] * (1 if batch == "performance" else 201 if batch == "1" else 200))))
    runs = {}
    with e2e.recorded(runs, "intraday") as result:
        e2e.run_clock(result, "intraday", tmp_path, [], launch)
    assert "--list --reporter=json" in commands[0] and len(commands) == 5
    assert "intraday: 601 tests in 3 batches" in capsys.readouterr().out
    assert runs["intraday"]["counts"]["passed"] == 601 and runs["intraday"]["error"] is None

    # A narrowed run is not listed; a suite that cannot be listed fails the clock.
    commands.clear()
    with e2e.recorded(runs, "weekend") as result:
        e2e.run_clock(result, "weekend", tmp_path, ["--grep", "x"], lambda command: (
            commands.append(command),
            (tmp_path / "results.json").write_text(json.dumps(report(["expected"])))))
    assert len(commands) == 1 and "--list" not in commands[0]
    assert runs["weekend"]["error"] is None
    (tmp_path / "suite.json").unlink()
    with e2e.recorded(runs, "after-close") as result:
        e2e.run_clock(result, "after-close", tmp_path, [], lambda _command: None)
    assert runs["after-close"]["error"].startswith("Could not list the browser tests")


def test_a_clock_that_stops_early_fails(tmp_path):
    from scripts import e2e

    runs = {}
    with e2e.recorded(runs, "intraday") as result:
        result["counts"] = e2e.outcome(tmp_path / "missing.json")
    assert runs["intraday"]["error"] == "incomplete report"
    with e2e.recorded(runs, "weekend"):
        raise RuntimeError("Browser web container exited; see web.log")
    assert runs["weekend"]["counts"] is None
    assert runs["weekend"]["error"] == "Browser web container exited; see web.log"


@pytest.mark.parametrize("extra", [[], ["--all"]])
def test_guest_purge_runs_in_the_web_container(isolated_profile, monkeypatch, extra):
    (isolated_profile / "deploy/.env").write_text("IIRP_DB_PASSWORD=synthetic\n")
    events = []
    monkeypatch.setattr(cli.sys, "argv", ["iirp", "guest-purge", *extra])
    monkeypatch.setattr(cli, "run", lambda args: events.append(args))
    cli.main()
    (command,) = events
    assert command[-4 - len(extra):] == ["python", "-m", "iirp.guest", "purge", *extra]
    assert command[command.index("exec"):][:3] == ["exec", "-T", "web"]


def test_a_missing_guest_identity_key_does_not_stop_other_commands():
    """A host that set the guest port before the key existed still runs ./iirp stop, status
    and backup (Compose reads every file first); the guest process itself refuses to start
    without the key (iirp.guest.refuse_missing_key), and ./iirp start creates it."""
    text = (cli.ROOT / "deploy/compose.guest.yaml").read_text()
    (line,) = [line for line in text.splitlines() if "IIRP_GUEST_PRINCIPAL_KEY:" in line]
    assert "${IIRP_GUEST_PRINCIPAL_KEY:-}" in line and ":?" not in line


@pytest.mark.parametrize("name,running,image,steps", [
    ("one", "postgres", True, ["build", "up", "run"]),
    ("one", "postgres web worker", True, []),
    (None, "postgres web worker", True, ["run"]),
    (None, "", False, ["build", "run"]),
])
def test_restore_runs_beside_the_database_alone(isolated_profile, monkeypatch, name, running,
                                                image, steps):
    def docker(args, **_kwargs):
        services = "--services" in args
        return type("Done", (), {"returncode": 0 if services or image else 1,
                                 "stdout": running if services else "app:local"})()

    commands = []
    monkeypatch.setattr(cli.subprocess, "run", docker)
    monkeypatch.setattr(cli, "build_runtime", lambda _selected: commands.append(["build"]))
    monkeypatch.setattr(cli, "run", lambda args: commands.append(args[1:]))
    if name and not steps:
        with pytest.raises(SystemExit, match="web, worker of this installation is running"):
            cli.restore(["compose"], [name])
    else:
        cli.restore(["compose"], [name] if name else [])
    assert [command[0] for command in commands] == steps
    if "up" in steps:
        assert commands[1][-1] == "postgres"
    if steps:
        assert commands[-1][-2:] == (["restore", name] if name else ["scripts/backup.py", "restore"])


@pytest.mark.parametrize("argv,script", [
    (["backup"], ["create"]),
    (["restore-verify", "/app/backups/one"], ["verify", "/app/backups/one"]),
    (["backup-move", "--back"], ["move", "--back"]),
])
def test_backup_commands_run_in_a_container_of_their_own(isolated_profile, monkeypatch, argv,
                                                         script):
    commands = []
    monkeypatch.setattr(cli.sys, "argv", ["iirp", *argv])
    monkeypatch.setattr(cli, "run", lambda args: commands.append(args))
    cli.main()
    (command,) = commands
    assert command[command.index("run"):] == [
        "run", "--rm", "--no-deps", "-T", "worker", "python", "scripts/backup.py", *script]

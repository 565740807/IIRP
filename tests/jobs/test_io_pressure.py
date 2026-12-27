"""IO pressure for the idle rules: the database server's own cgroup, else the whole machine's.

Uses a disposable iirp_v1_test_* database.
"""

import logging

from iirp.db import session
from iirp.jobs import idle
from sqlalchemy import text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

PRESSURE = "some avg10=30.00 avg60=1 avg300=1 total=1\nfull avg10=12.50 avg60=1 avg300=1 total=1\n"


def test_the_full_line_gives_the_figure_and_an_unreadable_machine_file_none(tmp_path):
    assert idle.full_avg10(PRESSURE) == 12.5
    machine = tmp_path / "io"
    machine.write_text(PRESSURE)
    assert idle.machine_pressure(machine) == 12.5
    assert idle.machine_pressure(tmp_path / "missing") is None


def test_the_server_reads_the_pressure_file_of_its_own_cgroup(monkeypatch):
    # What the server would read: its cgroup entry, then that cgroup's pressure file.
    monkeypatch.setattr(idle, "SERVER_CGROUP", text("SELECT '0::/system.slice/db.scope\n'"))
    monkeypatch.setattr(idle, "SERVER_FILE", text(
        "SELECT CASE WHEN :path = '/sys/fs/cgroup/system.slice/db.scope/io.pressure' "
        f"THEN '{PRESSURE}' END"))
    with session() as s:
        assert idle.server_pressure(s) == (12.5, None)
    # A container's own cgroup namespace names its root.
    monkeypatch.setattr(idle, "SERVER_CGROUP", text("SELECT '0::/\n'"))
    with session() as s:
        assert idle.server_pressure(s) == (None, "no_cgroup")
    monkeypatch.setattr(idle, "SERVER_FILE", text(
        f"SELECT CASE WHEN :path = '/sys/fs/cgroup/io.pressure' THEN '{PRESSURE}' END"))
    with session() as s:
        assert idle.server_pressure(s) == (12.5, None)
    # cgroup v1 only: no unified entry.
    monkeypatch.setattr(idle, "SERVER_CGROUP", text("SELECT '4:memory:/x\n'"))
    with session() as s:
        assert idle.server_pressure(s) == (None, "no_cgroup")


def test_a_refused_read_leaves_the_callers_transaction_usable(monkeypatch):
    # A role without the right to read server files: NULL, no error.
    monkeypatch.setattr(idle, "SERVER_CGROUP", text("SELECT NULL::text"))
    with session() as s:
        assert idle.server_pressure(s) == (None, "unreadable")
    # Any other refusal: the savepoint rolls back, the caller's transaction goes on.
    monkeypatch.setattr(idle, "SERVER_CGROUP", text("SELECT pg_read_file('/no/such/file')"))
    with session() as s, s.begin():
        assert idle.server_pressure(s) == (None, "unreadable")
        assert s.scalar(text("SELECT 1")) == 1


def test_the_test_server_reads_its_own_figure_and_a_role_without_the_right_does_not():
    # The disposable server runs in a container with cgroup v2, like the database in Compose.
    with session() as s:
        pressure, cause = idle.server_pressure(s)
    assert cause is None and 0 <= pressure <= 100
    with session() as s, s.begin():
        s.execute(text("SET LOCAL ROLE pg_monitor"))
        assert idle.server_pressure(s) == (None, "unreadable")


def test_without_the_servers_figure_the_machines_is_used_with_one_warning(
        monkeypatch, tmp_path, caplog):
    machine = tmp_path / "io"
    machine.write_text(PRESSURE.replace("12.50", "40.00"))
    monkeypatch.setattr(idle, "PRESSURE", machine)
    server = {"read": (3.0, None)}
    monkeypatch.setattr(idle, "server_pressure", lambda s: server["read"])
    caplog.set_level(logging.INFO)
    with session() as s:
        assert idle.io_pressure(s) == 3.0
        server["read"] = (None, "unreadable")
        assert [idle.io_pressure(s), idle.io_pressure(s)] == [40.0, 40.0]
        server["read"] = (5.0, None)
        assert idle.io_pressure(s) == 5.0
    assert [record.getMessage() for record in caplog.records] == [
        "io pressure from the whole machine reason=unreadable",
        "io pressure from the database server again"]


def test_only_the_servers_pressure_makes_the_idle_rules_wait(monkeypatch, tmp_path):
    # The machine stalls on another disk (a copy written elsewhere); the database does not.
    machine = tmp_path / "io"
    machine.write_text(PRESSURE.replace("12.50", "40.00"))
    monkeypatch.setattr(idle, "PRESSURE", machine)
    monkeypatch.setattr(idle, "disk_low", lambda s: False)
    threshold = float(idle.config()["io_pressure_full_avg10"])
    monkeypatch.setattr(idle, "server_pressure", lambda s: (threshold - 1, None))
    with session() as s:
        assert idle.pressured(s) is None
    monkeypatch.setattr(idle, "server_pressure", lambda s: (threshold + 1, None))
    with session() as s:
        assert idle.pressured(s) == ("io_pressure", idle.PRESSURE_WAIT)

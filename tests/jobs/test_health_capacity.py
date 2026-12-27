"""Disk headroom forecast and backup run time in the system health check."""

from datetime import timedelta, timezone

import pytest
from iirp.db import session
from iirp.messages import decode
from iirp.models import CollectionStrategy
from iirp.storage import inventory
from iirp.storage.capacity import days_to_low_disk, restore_need
from sqlalchemy import text

from tests.jobs.test_health import STAMP, groups, healthy_services  # noqa: F401
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

GB = 1024**3
RESERVE = 10 * GB


def name(at):
    return at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-0123456789ab"


def backup(started, minutes=40, database=3 * GB, payload=3 * GB, objects=100_000, dump=GB // 4):
    return {"name": name(started), "completed_at": (started + timedelta(minutes=minutes - 20)).isoformat(),
            "restore_verified_at": (started + timedelta(minutes=minutes)).isoformat(),
            "object_count": objects, "object_bytes": payload, "dump_bytes": dump,
            "database_size_bytes": database}


def storage(free, *backups, database=4 * GB, payload=4 * GB, objects=110_000):
    return {"free_bytes": free, "min_free_bytes": RESERVE, "database": database, "bytes": payload,
            "objects": objects, "backup_list": list(backups)}


def use(monkeypatch, state):
    monkeypatch.setattr("iirp.storage.maintenance.storage_state", lambda: state)


def test_growth_takes_free_space_and_raises_the_restore_need():
    earlier = {"database": 3 * GB, "payload": 3 * GB, "objects": 0, "dumps": 0}
    current = {"database": 4 * GB, "payload": 4 * GB, "objects": 0, "dumps": GB}
    # Need: 2 x 4 + 4 + 10 = 22 GB. A week took 1 + 1 + 1 GB and raised the need by 3 GB.
    assert restore_need(4 * GB, 4 * GB, 0, RESERVE) == 22 * GB
    assert days_to_low_disk(28 * GB, RESERVE, current, earlier, 7 * 86400) == pytest.approx(7.0)
    assert days_to_low_disk(20 * GB, RESERVE, current, earlier, 7 * 86400) == 0.0
    # No growth, or an old dump pruned: the margin does not narrow.
    assert days_to_low_disk(28 * GB, RESERVE, earlier, earlier, 7 * 86400) is None
    assert days_to_low_disk(28 * GB, RESERVE, earlier, earlier | {"dumps": GB}, 7 * 86400) is None


def test_a_forecast_under_two_weeks_warns_from_the_last_backup_at_least_three_days_old(monkeypatch):
    week = backup(STAMP - timedelta(days=7), objects=110_000)
    recent = backup(STAMP - timedelta(days=2), database=4 * GB, dump=0)
    # Since the week-old backup: database +1, files +1, its own dump 0.25 GB; need +3 GB.
    # 5.25 GB a week is 0.75 a day: 9.08 GB over the 22.4 GB need lasts 12 days.
    use(monkeypatch, storage(int(31.5 * GB), week, recent))
    group = groups()["disk_forecast"]
    assert group.severity == "warning" and group.action is None and group.since is None
    assert decode(group.message) == {"code": "health.disk_forecast", "params": {
        "days": 12, "free": int(31.5 * GB), "need": 22 * GB + 110_000 * 4096}}
    use(monkeypatch, storage(33 * GB, week, recent))
    assert "disk_forecast" not in groups()


def test_dumps_kept_on_another_disk_leave_the_forecast(monkeypatch):
    week = backup(STAMP - timedelta(days=7), objects=110_000, dump=2 * GB)
    recent = backup(STAMP - timedelta(days=2), database=4 * GB, dump=2 * GB)
    # On this disk the week took 1 + 1 GB and 4 GB of dumps and raised the need by 3 GB:
    # 10.6 GB over the need lasts 8 days. Without the dumps it lasts 14.
    use(monkeypatch, storage(33 * GB, week, recent))
    assert decode(groups()["disk_forecast"].message)["params"]["days"] == 8
    use(monkeypatch, storage(33 * GB, week, recent) | {"backup_dir_configured": True})
    assert "disk_forecast" not in groups()


def test_a_restore_server_of_its_own_splits_the_forecast(monkeypatch):
    week = backup(STAMP - timedelta(days=7), objects=110_000, dump=2 * GB)
    recent = backup(STAMP - timedelta(days=2), database=4 * GB, dump=2 * GB)
    separate = {"restore_disk_shared": False, "backup_dir_configured": True,
                "backups_on_restore_disk": True}
    files = 4 * GB + 110_000 * 4096
    # This disk keeps only the restored files (4.4 GB + 10): the week took 2 GB and raised
    # the need by 1 GB, so 3/7 GB a day. 20 GB free leaves 5.6 GB: 13 days.
    use(monkeypatch, storage(20 * GB, week, recent) | separate | {"restore_free_bytes": 100 * GB})
    assert decode(groups()["disk_forecast"].message)["params"] == {
        "days": 13, "free": 20 * GB, "need": RESERVE + files}
    # The restore server's disk needs two copies of the database (8 + 10 GB): its dumps took
    # 4 GB and the need rose 2 GB, 6/7 GB a day; 26 GB free lasts 9 days and comes first.
    use(monkeypatch, storage(30 * GB, week, recent) | separate | {"restore_free_bytes": 26 * GB})
    assert decode(groups()["disk_forecast"].message)["params"] == {
        "days": 9, "free": 26 * GB, "need": RESERVE + 8 * GB}
    use(monkeypatch, storage(30 * GB, week, recent) | separate | {
        "restore_free_bytes": 26 * GB, "backups_on_restore_disk": False})
    assert "disk_forecast" not in groups()


@pytest.mark.parametrize("backups", [
    [],                                                    # nothing to measure growth from
    [backup(STAMP - timedelta(days=2))],                   # too recent to read a week's growth
    [backup(STAMP - timedelta(days=7), database=None)],    # written before sizes were recorded
])
def test_no_forecast_without_a_baseline(monkeypatch, backups):
    use(monkeypatch, storage(GB * 23, *backups))
    assert "disk_forecast" not in groups()


def test_idle_backfills_held_by_a_short_disk_are_reported(monkeypatch):
    """Idle work waits below what the restore check needs and never goes on under 20 GB. Where
    that is more than the need, the forecast says nothing and every backfill stands still."""
    separate = {"restore_disk_shared": False, "restore_free_bytes": 100 * GB}
    # The restored files (4.4 GB) and the reserve need 14.4 GB here, so the 20 GB floor counts.
    use(monkeypatch, storage(20 * GB) | separate)
    assert "idle_disk_low" not in groups()
    use(monkeypatch, storage(20 * GB - 1) | separate)
    group = groups()["idle_disk_low"]
    assert (group.severity, group.action, group.since) == ("warning", None, None)
    assert decode(group.message) == {"code": "health.idle_disk_low",
                                     "params": {"free": 20 * GB - 1, "need": 20 * GB}}
    # With the scratch databases on this disk too, the check's own need counts (22.4 GB).
    need = 22 * GB + 110_000 * 4096
    use(monkeypatch, storage(need - 1))
    assert decode(groups()["idle_disk_low"].message)["params"]["need"] == need
    # The restore server's disk is short of two databases and the reserve.
    use(monkeypatch, storage(50 * GB) | separate | {"restore_free_bytes": 17 * GB})
    assert decode(groups()["idle_disk_low"].message)["params"] == {"free": 17 * GB, "need": 18 * GB}
    # Under the reserve itself one warning is enough; without sizes yet nothing is known.
    use(monkeypatch, storage(5 * GB) | {"disk_pressure": True})
    assert "disk_low" in groups() and "idle_disk_low" not in groups()
    use(monkeypatch, {"free_bytes": 5 * GB, "min_free_bytes": RESERVE})
    assert "idle_disk_low" not in groups()


def test_the_health_check_and_the_idle_window_need_the_same_space(monkeypatch):
    from iirp.jobs import idle
    from iirp.storage.capacity import RESTORE_PARTS

    monkeypatch.setattr(idle.backup_location, "restore_disk_shared", lambda: True)
    with session() as s:
        need = idle.required_free(s)
        assert need == idle.at_least(idle.restore_required(s, RESTORE_PARTS))
        sizes = {"database": s.scalar(text("SELECT pg_database_size(current_database())")),
                 "payload": 0, "objects": 0}
    use(monkeypatch, storage(need - 1, **sizes) | {"min_free_bytes": idle.settings().min_free_bytes})
    assert decode(groups()["idle_disk_low"].message)["params"]["need"] == need


def test_backups_that_no_longer_pass_their_restore_check_are_reported(monkeypatch):
    with session() as s, s.begin():
        s.get(CollectionStrategy, "backup").enabled = True

    def unchecked(days):
        return backup(STAMP - timedelta(days=days)) | {"restore_verified_at": None}

    # A check skipped because one passed within six days: the next is at most two weeks later.
    use(monkeypatch, storage(100 * GB, backup(STAMP - timedelta(days=14)), unchecked(7), unchecked(1)))
    assert "restore_check_stale" not in groups()
    # Two weekly checks failed in a row; each failed task is reported for a day only.
    passed = backup(STAMP - timedelta(days=16))
    use(monkeypatch, storage(100 * GB, passed, unchecked(9), unchecked(2)))
    group = groups()["restore_check_stale"]
    assert decode(group.message) == {"code": "health.restore_check_stale",
                                     "params": {"time": passed["restore_verified_at"]}}
    assert (group.severity, group.action.value) == ("warning", "maintenance")
    # None ever passed: counted from the oldest backup.
    use(monkeypatch, storage(100 * GB, unchecked(16), unchecked(9), unchecked(2)))
    assert "restore_check_stale" in groups()
    # Backups that stopped altogether have their own warning.
    use(monkeypatch, storage(100 * GB, backup(STAMP - timedelta(days=30))))
    assert "backup_stale" in groups() and "restore_check_stale" not in groups()


def test_a_backup_using_over_half_its_time_limit_warns(monkeypatch):
    with session() as s, s.begin():
        s.get(CollectionStrategy, "backup").enabled = True
    older = backup(STAMP - timedelta(days=14), minutes=200)
    use(monkeypatch, storage(100 * GB, older, backup(STAMP - timedelta(days=7), minutes=170)))
    assert "backup_slow" not in groups()
    newest = backup(STAMP - timedelta(days=1), minutes=181)
    use(monkeypatch, storage(100 * GB, older, newest))
    group = groups()["backup_slow"]
    assert decode(group.message) == {"code": "health.backup_slow", "params": {"minutes": 181, "limit": 6}}
    # A backup whose restore check has not finished is not timed yet.
    use(monkeypatch, storage(100 * GB, older | {"restore_verified_at": None}))
    assert "backup_slow" not in groups()


def test_a_backup_listing_read_before_its_newest_backup_turned_stale_is_not_trusted(monkeypatch):
    with session() as s, s.begin():
        s.get(CollectionStrategy, "backup").enabled = True
    last = backup(STAMP - timedelta(days=9))

    def listing(status, read_ago):
        return storage(100 * GB, last) | {"inventory_status": status,
                                          "inventory_measured_at": (STAMP - read_ago).isoformat()}

    # Read two days ago, before the newest backup it lists turned stale: a newer one may be
    # missing from it, and the read this started answers on the next one.
    use(monkeypatch, listing("stale", timedelta(days=2)))
    assert "backup_stale" not in groups()
    # Read after that moment: the backup is stale.
    use(monkeypatch, listing("fresh", timedelta(minutes=5)))
    assert decode(groups()["backup_stale"].message)["code"] == "health.backup_stale"
    # A listing that cannot be read again is trusted as it is, and so is one without its time.
    use(monkeypatch, listing("failed", timedelta(days=2)))
    assert "backup_stale" in groups()
    use(monkeypatch, storage(100 * GB, last))
    assert "backup_stale" in groups()


def test_manifest_database_size_is_read_and_older_cache_entries_parse_again(tmp_path):
    directory = tmp_path / "backups" / name(STAMP)
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(
        '{\n  "database_size_bytes": 1234,\n  "completed_at": "2026-10-23T22:00:00+00:00",\n'
        '  "objects": [\n    {"byte_size": 7}\n  ]\n}\n')
    stat = (directory / "manifest.json").stat()
    stale = {directory.name: {"identity": [stat.st_mtime_ns, stat.st_size], "object_count": 1}}
    _, entries, _, _ = inventory._backups(stale)
    assert entries[0]["database_size_bytes"] == 1234 and entries[0]["object_bytes"] == 7

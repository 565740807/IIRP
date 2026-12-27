"""Each job's memory record: complete when the files exist, shorter but never an error when not,
written however the job ends, and kept within its rotated files."""
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from iirp.jobs import job_memory, memory

from tests.jobs.test_memory import STATUS, fake

MIB = 1024 * 1024
STAT = "anon 314572800\nfile 104857600\nkernel 1000\n"


@pytest.fixture
def records(tmp_path):
    logdir = tmp_path / "logs"
    logdir.mkdir()
    job_memory.configure(logdir)
    yield logdir
    for handler in list(job_memory.RECORDS.handlers):
        job_memory.RECORDS.removeHandler(handler)
        handler.close()


def written(logdir):
    return [json.loads(line) for line in (logdir / job_memory.FILE).read_text().splitlines()]


def cgroup(tmp_path, current, peak, swap=0):
    root = tmp_path / "cgroup"
    (root / "memory.current").write_text(f"{current * MIB}\n")
    (root / "memory.peak").write_text(f"{peak * MIB}\n")
    (root / "memory.swap.current").write_text(f"{swap * MIB}\n")


JOB = SimpleNamespace(id="job-1", kind="sec_document")


def test_a_full_record_and_a_peak_that_rose(monkeypatch, tmp_path, records):
    fake(monkeypatch, tmp_path, files={"memory.stat": STAT})
    cgroup(tmp_path, current=500, peak=900, swap=100)
    with job_memory.measured(JOB):
        cgroup(tmp_path, current=650, peak=950, swap=120)
        job_memory.note_outcome("job-1", "SUCCEEDED")
    [entry] = written(records)
    assert entry["kind"] == "sec_document" and entry["id"] == "job-1"
    assert entry["outcome"] == "SUCCEEDED" and entry["running"] == 1
    assert entry["seconds"] >= 0 and entry["at"].endswith("Z")
    process = {"rss": 926720 * 1024, "hwm": 930000 * 1024}
    stat = {"anon": 300 * MIB, "file": 100 * MIB}
    assert entry["start"] == {"current": 500 * MIB, "swap": 100 * MIB, "peak": 900 * MIB,
                              **stat, **process}
    assert entry["end"] == {"current": 650 * MIB, "swap": 120 * MIB, "peak": 950 * MIB,
                            **stat, **process}
    assert entry["peak_rose"] is True


def test_a_peak_that_stayed_is_not_counted(monkeypatch, tmp_path, records):
    fake(monkeypatch, tmp_path)
    cgroup(tmp_path, current=500, peak=900)
    with job_memory.measured(JOB):
        cgroup(tmp_path, current=400, peak=900)
    [entry] = written(records)
    assert entry["peak_rose"] is False
    assert entry["outcome"] == "UNFINISHED"


def test_missing_files_leave_fields_out(monkeypatch, tmp_path, records):
    # cgroup v1 and no /proc status: nothing to read, still one record and no error.
    fake(monkeypatch, tmp_path, cgroup="12:memory:/docker/abc\n", status=None)
    with job_memory.measured(JOB):
        pass
    [entry] = written(records)
    assert entry["start"] == entry["end"] == {}
    assert "peak_rose" not in entry
    # A kernel without memory.peak: the other fields stay, the comparison is left out.
    fake_dir = tmp_path / "second"
    fake_dir.mkdir()
    fake(monkeypatch, fake_dir, files={"memory.current": "1048576\n"}, status=STATUS)
    with job_memory.measured(JOB):
        pass
    entry = written(records)[1]
    assert entry["end"]["current"] == MIB and "peak" not in entry["end"]
    assert "peak_rose" not in entry


def test_a_raising_job_is_recorded_and_still_raises(monkeypatch, tmp_path, records):
    fake(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError), job_memory.measured(JOB):
        job_memory.note_outcome("other-job", "SUCCEEDED")
        raise RuntimeError
    [entry] = written(records)
    assert entry["outcome"] == "raised:RuntimeError"


def test_an_unwritable_record_does_not_fail_the_job(monkeypatch, tmp_path, records, caplog):
    fake(monkeypatch, tmp_path)
    monkeypatch.setattr(job_memory, "record", lambda *_: 1 / 0)
    with job_memory.measured(JOB):
        finished = True
    assert finished
    assert "job memory record failed id=job-1 type=ZeroDivisionError" in caplog.text


def test_the_short_line_in_the_worker_log(monkeypatch, tmp_path, records, caplog):
    caplog.set_level(logging.INFO, logger="iirp.jobs.job_memory")
    fake(monkeypatch, tmp_path)
    cgroup(tmp_path, current=500, peak=900)
    with job_memory.measured(JOB):
        cgroup(tmp_path, current=520, peak=950)
        job_memory.note_outcome("job-1", "RETRY_WAIT")
    [line] = [r.getMessage() for r in caplog.records if r.name == "iirp.jobs.job_memory"]
    assert line.startswith("job memory kind=sec_document outcome=RETRY_WAIT seconds=")
    assert line.endswith(" running=1 current=520M peak=950M rss=905M change=(+20M) "
                         "peak_rose=True")


def test_records_rotate_within_their_size_limit(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, files={"memory.stat": STAT})
    cgroup(tmp_path, current=500, peak=900, swap=100)
    monkeypatch.setattr(job_memory, "RECORD_BYTES", 4096)
    logdir = tmp_path / "logs"
    logdir.mkdir()
    job_memory.configure(logdir)
    try:
        for n in range(200):
            with job_memory.measured(SimpleNamespace(id=f"job-{n}", kind="page_snapshot")):
                pass
    finally:
        for handler in list(job_memory.RECORDS.handlers):
            job_memory.RECORDS.removeHandler(handler)
            handler.close()
    files = sorted(path.name for path in logdir.iterdir())
    assert files == ["job-memory.jsonl"] + [f"job-memory.jsonl.{n}" for n in range(1, 5)]
    assert all(path.stat().st_size <= 4096 for path in logdir.iterdir())
    kept = list(job_memory.read_records(logdir, datetime.now(UTC) - timedelta(days=1)))
    # The newest records survive in order; the oldest were rotated away.
    assert kept[-1]["id"] == "job-199" and kept[0]["id"] != "job-0"
    assert [int(e["id"][4:]) for e in kept] == sorted(int(e["id"][4:]) for e in kept)


def test_the_production_files_hold_a_week(monkeypatch, tmp_path):
    """3,100 jobs a day for a week fit the rotated files several times over."""
    fake(monkeypatch, tmp_path, files={"memory.stat": STAT})
    cgroup(tmp_path, current=1023, peak=1024, swap=1023)
    entry = job_memory.record(SimpleNamespace(id="0" * 36, kind="market_long_history"),
                              "SUCCEEDED", job_memory.snapshot(), job_memory.snapshot(),
                              1234.56, 5)
    line = len(json.dumps(entry, separators=(",", ":"))) + 1
    total = job_memory.RECORD_BYTES * (job_memory.RECORD_BACKUPS + 1)
    assert total <= 30 * 1024 * 1024
    assert line * 3100 * 7 * 2 < total


def test_summary_by_kind(tmp_path):
    logdir = tmp_path
    now = datetime.now(UTC)
    old = (now - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def line(kind, start, end, rose, at=recent):
        return json.dumps({"at": at, "kind": kind, "start": {"current": start * MIB},
                           "end": {"current": end * MIB}, "peak_rose": rose})

    (logdir / "job-memory.jsonl.1").write_text(line("page_snapshot", 100, 300, True, old) + "\n")
    (logdir / "job-memory.jsonl").write_text("\n".join([
        line("page_snapshot", 100, 110, False), line("page_snapshot", 100, 130, True),
        line("sec_document", 100, 90, False), "not json",
        json.dumps({"at": recent, "kind": "sec_document", "start": {}, "end": {}}),
    ]) + "\n")
    rows = job_memory.summarize(job_memory.read_records(logdir, now - timedelta(days=7)))
    assert rows == [
        {"kind": "page_snapshot", "jobs": 2, "peak_rose": 1, "mean_change_mib": 20.0,
         "max_change_mib": 30.0},
        {"kind": "sec_document", "jobs": 2, "peak_rose": 0, "mean_change_mib": -10.0,
         "max_change_mib": -10.0},
    ]


def test_memory_readers_return_bytes(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, files={"memory.current": "851443712\n", "memory.peak": "max\n",
                                       "memory.stat": "anon x\nfile 4096\n"})
    assert memory.cgroup_bytes() == {"current": 851443712, "file": 4096}
    assert memory.process_bytes() == {"rss": 926720 * 1024, "hwm": 930000 * 1024}


def test_the_summary_command(tmp_path, capsys):
    record = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": "page_snapshot",
              "start": {"current": 100 * MIB}, "end": {"current": 112 * MIB}, "peak_rose": True}
    (tmp_path / "job-memory.jsonl").write_text(json.dumps(record) + "\n")
    job_memory.main(["--days", "1", "--logdir", str(tmp_path)])
    header, row = capsys.readouterr().out.splitlines()
    assert header.split() == ["kind", "jobs", "mean", "MiB", "max", "MiB", "peak", "rose"]
    assert row.split() == ["page_snapshot", "1", "12.0", "12.0", "1"]


def status(rss_mib):
    return f"Name:\tpython\nVmHWM:\t {rss_mib * 1024} kB\nVmRSS:\t {rss_mib * 1024} kB\n"


def test_a_job_that_grew_the_process_returns_the_freed_heap(monkeypatch, tmp_path, records,
                                                             caplog):
    caplog.set_level(logging.INFO, logger="iirp.jobs.job_memory")
    fake(monkeypatch, tmp_path, status=status(600))
    cgroup(tmp_path, current=900, peak=1200)
    released = []

    def release():
        released.append(True)
        (tmp_path / "proc" / "status").write_text(status(640))
        cgroup(tmp_path, current=950, peak=1500)
        return True

    monkeypatch.setattr(job_memory, "release_heap", release)
    with job_memory.measured(JOB):
        (tmp_path / "proc" / "status").write_text(status(900))
        cgroup(tmp_path, current=1200, peak=1500)
    [entry] = written(records)
    assert released == [True]
    assert entry["end"]["rss"] == 900 * MIB and entry["end"]["current"] == 1200 * MIB
    assert entry["trimmed"]["rss"] == 640 * MIB and entry["trimmed"]["current"] == 950 * MIB
    [line] = [r.getMessage() for r in caplog.records if r.name == "iirp.jobs.job_memory"]
    assert line.endswith(" rss=900M change=(+300M) peak_rose=True trimmed_rss=640M")


def test_a_job_that_left_the_process_as_it_was_trims_nothing(monkeypatch, tmp_path, records):
    fake(monkeypatch, tmp_path, status=status(600))
    monkeypatch.setattr(job_memory, "release_heap", lambda: pytest.fail("trimmed"))
    with job_memory.measured(JOB):
        # Just under the growth that trims, and a process that shrank.
        (tmp_path / "proc" / "status").write_text(status(631))
    with job_memory.measured(JOB):
        (tmp_path / "proc" / "status").write_text(status(500))
    assert ["trimmed" in entry for entry in written(records)] == [False, False]


def test_where_the_heap_cannot_be_trimmed_the_record_says_nothing(monkeypatch, tmp_path,
                                                                  records):
    fake(monkeypatch, tmp_path, status=status(600))
    monkeypatch.setattr(job_memory, "release_heap", lambda: False)
    with job_memory.measured(JOB):
        (tmp_path / "proc" / "status").write_text(status(800))
    [entry] = written(records)
    assert "trimmed" not in entry and entry["end"]["rss"] == 800 * MIB


def test_release_heap_runs_in_this_process():
    # The test image runs GNU's C library, as the worker's does.
    assert memory.release_heap() is True


def test_housekeeping_releases_what_polls_freed_and_logs_a_large_release(monkeypatch, tmp_path,
                                                                        caplog):
    caplog.set_level(logging.INFO)
    fake(monkeypatch, tmp_path, status=status(800))
    sizes = iter([700, 695])

    def release():
        (tmp_path / "proc" / "status").write_text(status(next(sizes)))
        return True

    monkeypatch.setattr(memory, "release_heap", release)
    assert memory.release_between_jobs() == (800 * MIB, 700 * MIB)
    assert "heap released between jobs rss=800M->700M" in caplog.text
    caplog.clear()
    # 5 MiB back: under the 16 MiB worth a line.
    assert memory.release_between_jobs() == (700 * MIB, 695 * MIB)
    assert "heap released" not in caplog.text
    monkeypatch.setattr(memory, "release_heap", lambda: False)
    assert memory.release_between_jobs() is None

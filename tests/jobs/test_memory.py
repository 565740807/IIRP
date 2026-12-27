"""Memory fields of stall records and slow rounds: read what exists, skip the rest quietly."""
import logging

from iirp.jobs import memory, timing

STATUS = """Name:\tpython
VmPeak:\t 1200000 kB
VmHWM:\t  930000 kB
VmRSS:\t  926720 kB
RssAnon:\t  900000 kB
VmSwap:\t  158720 kB
Threads:\t12
"""
EVENTS = "low 0\nhigh 0\nmax 6730\noom 1\noom_kill 1\noom_group_kill 0\n"


def fake(monkeypatch, tmp_path, *, cgroup="0::/\n", files=None, status=STATUS):
    process, cgroups = tmp_path / "proc", tmp_path / "cgroup"
    process.mkdir()
    cgroups.mkdir()
    if cgroup is not None:
        (process / "cgroup").write_text(cgroup)
    if status is not None:
        (process / "status").write_text(status)
    for name, text in (files or {}).items():
        path = cgroups / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    monkeypatch.setattr(memory, "PROCESS", process)
    monkeypatch.setattr(memory, "CGROUPS", cgroups)


def test_a_container_cgroup_and_process(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, files={"memory.current": "851443712\n",
                                       "memory.swap.current": "241172480\n",
                                       "memory.events": EVENTS})
    assert memory.cgroup_memory() == ("current=812M,swap=230M,low=0,high=0,max=6730,oom=1,"
                                      "oom_kill=1,oom_group_kill=0")
    assert memory.process_memory() == "rss=905M,swap=155M"


def test_a_host_cgroup_path_is_followed(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, cgroup="0::/system.slice/worker.scope\n",
         files={"system.slice/worker.scope/memory.current": "1073741824\n"})
    assert memory.cgroup_memory() == "current=1024M"


def test_missing_or_unexpected_files_are_skipped(monkeypatch, tmp_path):
    # cgroup v1 lists controllers, not the unified hierarchy.
    fake(monkeypatch, tmp_path, cgroup="12:memory:/docker/abc\n1:cpu:/docker/abc\n", status=None)
    assert memory.cgroup_memory() == "unavailable"
    assert memory.process_memory() == "unavailable"


def test_unreadable_values_are_left_out(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, files={"memory.current": "max\n",
                                       "memory.swap.current": "",
                                       "memory.events": "max 3\nbroken\noom x\n"},
         status="VmRSS:\tunknown\nVmSwap:\t2048 kB\n")
    assert memory.cgroup_memory() == "max=3"
    assert memory.process_memory() == "swap=2M"


def test_no_proc_at_all(monkeypatch, tmp_path):
    monkeypatch.setattr(memory, "PROCESS", tmp_path / "missing")
    assert memory.cgroup_directory() is None
    assert memory.cgroup_memory() == "unavailable"
    assert memory.process_memory() == "unavailable"


def test_a_slow_round_reports_the_process_memory(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    fake(monkeypatch, tmp_path)
    times = timing.StepTimes()
    with times.step("schedule_tick"):
        pass
    times.log_if_slow("coordinator round", threshold=0)
    [record] = caplog.records
    assert record.getMessage().startswith("coordinator round slow seconds=")
    assert record.getMessage().endswith(" memory=rss=905M,swap=155M")

"""This process's and its cgroup's memory, for stall records, slow coordinator rounds and
each job's memory record.

Each reader returns the fields it could read: outside a container, under cgroup v1 or on a
system without one of these files the record has fewer fields, and never an error.
"""
import ctypes
import logging
from pathlib import Path

PROCESS = Path("/proc/self")
CGROUPS = Path("/sys/fs/cgroup")
MIB = 1024 * 1024


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def _number(path: Path) -> int | None:
    value = _read(path).strip()
    return int(value) if value.isdigit() else None


def cgroup_directory() -> Path | None:
    """This process's unified (v2) cgroup, e.g. ``/sys/fs/cgroup`` inside a container."""
    for line in _read(PROCESS / "cgroup").splitlines():
        if line.startswith("0::"):
            return CGROUPS / line[3:].strip().lstrip("/")
    return None


def cgroup_memory() -> str:
    """``current=812M,swap=230M,low=0,high=0,max=6730,oom=0,oom_kill=0,…`` of this cgroup:
    its memory and swap in use and its ``memory.events`` counters."""
    directory = cgroup_directory()
    if directory is None:
        return "unavailable"
    fields = []
    for name, file in (("current", "memory.current"), ("swap", "memory.swap.current")):
        value = _number(directory / file)
        if value is not None:
            fields.append(f"{name}={value // MIB}M")
    for line in _read(directory / "memory.events").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            fields.append(f"{parts[0]}={parts[1]}")
    return ",".join(fields) or "unavailable"


def process_memory() -> str:
    """``rss=905M,swap=155M``: this process's resident and swapped-out memory."""
    fields = []
    for line in _read(PROCESS / "status").splitlines():
        key, _, value = line.partition(":")
        parts = value.split()
        if key in ("VmRSS", "VmSwap") and parts and parts[0].isdigit():
            fields.append(f"{key[2:].lower()}={int(parts[0]) // 1024}M")
    return ",".join(fields) or "unavailable"


def cgroup_bytes() -> dict[str, int]:
    """This cgroup's memory and swap in use, its highest memory since it began (``memory.peak``,
    only read), and the anonymous and file-cache parts of the memory in use, in bytes."""
    directory = cgroup_directory()
    if directory is None:
        return {}
    values = {}
    for name, file in (("current", "memory.current"), ("swap", "memory.swap.current"),
                       ("peak", "memory.peak")):
        value = _number(directory / file)
        if value is not None:
            values[name] = value
    for line in _read(directory / "memory.stat").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("anon", "file") and parts[1].isdigit():
            values[parts[0]] = int(parts[1])
    return values


def process_bytes() -> dict[str, int]:
    """This process's resident memory now and at its highest (VmRSS, VmHWM), in bytes."""
    values = {}
    for line in _read(PROCESS / "status").splitlines():
        key, _, value = line.partition(":")
        parts = value.split()
        if key in ("VmRSS", "VmHWM") and parts and parts[0].isdigit():
            values[key[2:].lower()] = int(parts[0]) * 1024
    return values


def release_heap() -> bool:
    """Return the free pages of the C library's heap to the system (``malloc_trim``). Memory a
    job freed otherwise stays in the process for its later use, counted in its cgroup as if in
    use. Whether it ran: false where the C library is not GNU's."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        return False
    return True


def release_between_jobs(report_bytes: int = 16 * MIB) -> tuple[int, int] | None:
    """``release_heap`` for what the worker's polls and ticks freed outside any job (run from its
    housekeeping, every ten minutes); a release of at least ``report_bytes`` is logged. The
    process's resident size before and after, or None where nothing ran."""
    before = process_bytes().get("rss")
    if before is None or not release_heap():
        return None
    after = process_bytes().get("rss", before)
    if before - after >= report_bytes:
        logging.info("heap released between jobs rss=%sM->%sM", before // MIB, after // MIB)
    return before, after

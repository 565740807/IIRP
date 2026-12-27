"""Shared conservative capacity estimates for UI and backup/restore guards."""

FILE_ALLOCATION_ALLOWANCE = 4096
# What a restore check writes: two databases' worth of scratch database (the restored
# copy and its indexes), and every source file. Both go to one disk unless the scratch
# databases are on a restore server of their own (``backup_location.restore_disk_shared``).
RESTORE_PARTS = ("databases", "files")


def restore_bytes(database_bytes: int, payload_bytes: int, object_count: int,
                  parts=RESTORE_PARTS) -> int:
    """Bytes the restore check writes, of ``parts``."""
    if min(database_bytes, payload_bytes, object_count) < 0:
        raise ValueError("capacity inputs must be nonnegative")
    sizes = {"databases": 2 * database_bytes,
             "files": payload_bytes + object_count * FILE_ALLOCATION_ALLOWANCE}
    return sum(sizes[part] for part in parts)


def temporary_bytes(kind: str, database_bytes: int, payload_bytes: int, object_count: int) -> int:
    """Backup input is the missing pool subset; restore input is the manifest."""
    if min(database_bytes, payload_bytes, object_count) < 0:
        raise ValueError("capacity inputs must be nonnegative")
    if kind == "restore":
        return restore_bytes(database_bytes, payload_bytes, object_count)
    if kind != "backup":
        raise ValueError("unknown capacity operation")
    return database_bytes + payload_bytes + object_count * FILE_ALLOCATION_ALLOWANCE


def capacity_sufficient(free_bytes: int | None, required_bytes: int | None, reserve_bytes: int) -> bool | None:
    if free_bytes is None or required_bytes is None:
        return None
    return free_bytes >= reserve_bytes + required_bytes


def restore_need(database_bytes: int, payload_bytes: int, object_count: int, reserve_bytes: int,
                 parts=RESTORE_PARTS) -> int:
    """Free bytes the weekly restore check needs on a disk taking ``parts`` of it, reserve
    included; the ``disk_low`` rule of idle backfills keeps this much free. The check restores
    every object unpacked, so it needs the objects' own bytes however compactly the backup
    keeps them."""
    return restore_bytes(database_bytes, payload_bytes, object_count, parts) + reserve_bytes


# What the application's own growth takes on a disk: the database and its source files,
# and the backups' dumps and packs while kept there.
GROWTH_KEYS = ("database", "payload", "dumps", "pool")


def days_to_low_disk(free_bytes: int, reserve_bytes: int, current: dict, earlier: dict,
                     seconds: float, taken_keys=GROWTH_KEYS, parts=RESTORE_PARTS) -> float | None:
    """Days until free space falls below ``restore_need``, at the growth between two
    measurements ``seconds`` apart; None while that growth does not narrow the margin.

    ``current`` and ``earlier`` hold ``database``, ``payload`` and ``objects`` (source files),
    ``dumps`` (backup dump bytes kept) and optionally ``pool`` (backup pack bytes kept). The
    application's own growth both takes free space (database, files, dumps, packs) and raises
    the need (two database copies, the files); other use of the disk is not forecast. A disk
    taking only ``parts`` of the restore check loses free space only to ``taken_keys``.
    """
    if seconds <= 0:
        return None
    need = restore_need(current["database"], current["payload"], current["objects"],
                        reserve_bytes, parts)
    raised = need - restore_need(earlier["database"], earlier["payload"], earlier["objects"],
                                 reserve_bytes, parts)
    taken = sum(current.get(key, 0) - earlier.get(key, 0) for key in taken_keys)
    daily = (raised + taken) / (seconds / 86400)
    if daily <= 0:
        return None
    return max(0.0, (free_bytes - need) / daily)

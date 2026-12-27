import hashlib
import os
import shutil
import tempfile
import time
from pathlib import Path

from iirp.config import settings
from iirp.messages import UserError, msg

# A file saved again this recently stays when its row expires: whoever saved it registers the
# content in a transaction of its own, which ends (or fails) well within this time.
RESAVED_SECONDS = 3600


def _kept(final):
    """Whether the file is there already, marked as saved again now (``_resaved``)."""
    try:
        os.utime(final)
    except FileNotFoundError:
        return False
    except PermissionError:
        pass  # Another user's file (restored by hand) is read as it is.
    return True


def _resaved(path):
    """Whether the file was written or saved again within RESAVED_SECONDS."""
    try:
        return time.time() - path.stat().st_mtime < RESAVED_SECONDS
    except FileNotFoundError:
        return False


def save_object(payload: bytes, media_type="application/json"):
    if not payload or len(payload) > 128 * 1024**2:
        raise UserError("storage.object_size")
    root = settings().runtime_dir
    if disk_low():
        raise DiskLow(msg("storage.disk_low"))
    digest = hashlib.sha256(payload).hexdigest()
    rel = f"objects/{digest[:2]}/{digest}"
    final = root / rel
    final.parent.mkdir(parents=True, exist_ok=True)
    if _kept(final):
        if hashlib.sha256(final.read_bytes()).hexdigest() != digest:
            raise OSError(msg("storage.hash_mismatch"))
    else:
        fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=final.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, final)
            directory_fd = os.open(final.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            Path(tmp).unlink(missing_ok=True)
    return {
        "sha256": digest,
        "relative_path": rel,
        "byte_size": len(payload),
        "media_type": media_type,
    }


class DiskLow(OSError):
    """Less space is free than ``min_free_bytes``: nothing new is saved until there is more."""


def disk_low() -> bool:
    root = settings().runtime_dir
    root.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(root).free < settings().min_free_bytes


def response_evidence(data, sources):
    """Separate immutable content from observation metadata without losing raw evidence.

    Call after separately saving source_documents and filing XML. Existing source
    objects are never rewritten. The returned observation metadata belongs on the
    SourceObservation row, not in the content hash of an unchanged response.
    """
    import base64
    import json

    # Only these branches are edited. Prices, windows and other large result
    # trees are read-only during encoding; copying them doubled peak residency.
    content = dict(data)
    if "source_documents" in content:
        content["source_documents"] = [dict(document) for document in content["source_documents"]]
    if content.get("filing"):
        content["filing"] = dict(content["filing"])
    observation = {key: content.pop(key) for key in ("fetched_at", "timing") if key in content}

    def reference(url, payload, encoding):
        raw = base64.b64decode(payload, validate=True) if encoding == "base64" else payload.encode()
        source = sources.get(url)
        if (not source or source["sha256"] != hashlib.sha256(raw).hexdigest()
                or source["byte_size"] != len(raw)):
            raise UserError("storage.reference_mismatch")
        return {key: source[key] for key in ("sha256", "byte_size")}

    for document in content.get("source_documents", []):
        if "payload" in document:
            document["payload_ref"] = reference(document["url"], document["payload"], document.get("encoding"))
            del document["payload"]
    filing = content.get("filing") or {}
    if filing.get("xml_payload"):
        filing["xml_payload_ref"] = reference(filing["document_url"], filing["xml_payload"], filing.get("xml_encoding"))
        del filing["xml_payload"]
    payload = {"_iirp_evidence_format": "response-v2", "data": content}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode(), observation


DISCOVERY_RETENTION_DAYS = 7
RESPONSE_RETENTION_HOURS = 24


def discovery_expiry():
    """Refetchable SEC list pages, index files and discovery response JSON."""
    from datetime import timedelta

    from iirp.models import now

    return now() + timedelta(days=DISCOVERY_RETENTION_DAYS)


def response_expiry(kind):
    """Expiry of a job's response JSON; None keeps it.

    Filing documents are saved separately and stay permanent. Responses can be
    fetched or computed again: SEC ones are kept a week for diagnosis, price
    and compute responses as long as the price cache.
    """
    from datetime import timedelta

    from iirp.models import now

    if kind.startswith("sec_"):
        return discovery_expiry()
    return now() + timedelta(hours=RESPONSE_RETENTION_HOURS)


def register_object(s, source):
    """Insert a saved object row; a permanent use of the same content wins.

    ``source`` may carry ``expires_at``. An existing expiring row becomes
    permanent when registered without expiry and otherwise keeps the later
    expiry; a permanent row never gains one.
    """
    from sqlalchemy import func
    from sqlalchemy.dialects.postgresql import insert

    from iirp.models import SourceObject

    expires_at = source.get("expires_at")
    statement = insert(SourceObject).values(**{**source, "expires_at": expires_at})
    s.execute(statement.on_conflict_do_update(
        index_elements=[SourceObject.sha256],
        set_={"expires_at": None if expires_at is None else
              func.greatest(SourceObject.expires_at, statement.excluded.expires_at)},
        where=SourceObject.expires_at.is_not(None),
    ))


# Objects per transaction. Each costs cold random reads of the object, observation and filing
# indexes (about 20 ms on the shared disk): from a cold disk a batch of 500 took about 10 s and
# 100 about 4 s, past or near the 5 s statement timeout; 25 take under a second after the
# tick's first. A tick goes on with further batches up to EXPIRY_MAX_PER_TICK.
EXPIRY_BATCH = 25
EXPIRY_MAX_PER_TICK = 5000


def expire_sources(limit=EXPIRY_MAX_PER_TICK):
    """Delete expired objects, their observations and files in bounded batches.

    Holds the maintenance lock so a running backup never loses a file it has
    listed. Content also referenced by a permanent fact is made permanent
    instead. Files are unlinked only after commit and only when no row has
    re-registered the same content meanwhile, nor a writer has just found the file there
    (``_resaved``) and is about to: an index read again every week expires at about the time
    it is read again, and a row without its file fails every backup.
    """
    from sqlalchemy import delete, select, update

    from iirp.db import session
    from iirp.models import (
        Coverage,
        CoverageSegment,
        FilingVersion,
        SourceObject,
        SourceObservation,
        now,
    )
    from iirp.storage.maintenance import maintenance_lock

    removed = {"objects": 0, "bytes": 0}
    try:
        lock = maintenance_lock()
        lock.__enter__()
    except ValueError:
        return {**removed, "skipped": "maintenance_busy"}
    try:
        while removed["objects"] < limit:
            with session() as s, s.begin():
                rows = s.execute(
                    select(SourceObject.sha256, SourceObject.relative_path, SourceObject.byte_size)
                    .where(SourceObject.expires_at < now())
                    .order_by(SourceObject.expires_at)
                    .limit(EXPIRY_BATCH)
                    .with_for_update(skip_locked=True)
                ).all()
                if not rows:
                    break
                hashes = [row.sha256 for row in rows]
                permanent = set()
                for model in (FilingVersion, Coverage):
                    permanent.update(s.scalars(select(model.source_hash).where(model.source_hash.in_(hashes))))
                if permanent:
                    s.execute(update(SourceObject).where(SourceObject.sha256.in_(permanent))
                              .values(expires_at=None))
                doomed = [row for row in rows if row.sha256 not in permanent]
                gone = [row.sha256 for row in doomed]
                s.execute(delete(SourceObservation).where(SourceObservation.source_hash.in_(gone)))
                s.execute(update(CoverageSegment).where(CoverageSegment.source_hash.in_(gone))
                          .values(source_hash=None))
                s.execute(delete(SourceObject).where(SourceObject.sha256.in_(gone)))
            root = settings().runtime_dir
            with session() as s:
                again = set(s.scalars(select(SourceObject.sha256).where(SourceObject.sha256.in_(gone))))
            for row in doomed:
                if row.sha256 not in again and not _resaved(root / row.relative_path):
                    (root / row.relative_path).unlink(missing_ok=True)
                    removed["objects"] += 1
                    removed["bytes"] += row.byte_size
            if len(rows) < EXPIRY_BATCH:
                break
    finally:
        lock.__exit__(None, None, None)
    return removed

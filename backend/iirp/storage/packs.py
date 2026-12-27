"""Backup object packs: source files kept in a few large files instead of one file each.

A slow second disk (an SMR disk takes small files at about 1 MB/s) writes one large file in
order about fifteen times faster than many small ones and reads it eight times faster. A
pack is written once, in order, and never changed. A backup writes the objects no earlier
pack holds into new packs; its manifest names the pack of each object, so later backups
reference the same packs.

Layout, integers big-endian::

    header   b"IIRPPACK" version:u32
    record   b"OBJ1" sha256:32 byte_size:u64 codec:u8, followed by the stored bytes
    ...
    index    per record: sha256:32 offset:u64 byte_size:u64 stored_size:u64 codec:u8
    trailer  index_offset:u64 count:u64 index_sha256:32 b"IIRPIDX1"

Codec 1 stores one zstd frame (level 3), codec 0 the bytes as they are (content zstd does
not shrink). The trailer hashes the index and the index holds each object's SHA-256 and
length, so a pack is checked on its own: every read hashes what it decompresses.
"""

import hashlib
import os
import re
import struct
from typing import NamedTuple

import zstandard

HEADER = b"IIRPPACK" + struct.pack(">I", 1)
RECORD = struct.Struct(">4s32sQB")
ENTRY = struct.Struct(">32sQQQB")
TRAILER = struct.Struct(">QQ32s8s")
RECORD_MAGIC, INDEX_MAGIC = b"OBJ1", b"IIRPIDX1"
NONE, ZSTD = 0, 1
LEVEL = 3
# Pack file names: portable to the disk's other systems (Windows).
NAME = re.compile(r"pack-[A-Za-z0-9_-]+\.zpk")
# A pack past this size is closed and the next one opened.
PACK_MAX_BYTES = 1024**3
# With ``bounded``, written bytes are forced to disk and dropped from the page cache every
# SYNC_BYTES: a slow disk then never holds much of the kernel's global dirty-page limit,
# which every writer on the host, the database included, waits on once it is full.
SYNC_BYTES = 32 * 1024**2
CHUNK = 1024**2
# Objects up to this size are compressed in memory (nearly all); larger ones are streamed.
INLINE_BYTES = 8 * 1024**2


class Entry(NamedTuple):
    offset: int
    byte_size: int
    stored_size: int
    codec: int


class PackError(ValueError):
    """A pack, or one object in it, is damaged; names both."""

    def __init__(self, pack, sha256, reason):
        super().__init__(f"pack {pack}, object {sha256 or '-'}: {reason}")
        self.pack, self.sha256, self.reason = pack, sha256, reason

    def record(self):
        return {"pack": self.pack, "object": self.sha256, "reason": self.reason}


def drop_cache(stream):
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


class Output:
    """A new file written in order; with ``bounded``, at most SYNC_BYTES are not yet on disk."""

    def __init__(self, path, bounded):
        self.stream, self.bounded, self.size, self.synced = path.open("xb"), bounded, 0, 0

    def write(self, data):
        self.stream.write(data)
        self.size += len(data)
        if self.bounded and self.size - self.synced >= SYNC_BYTES:
            self.sync()

    def sync(self):
        self.stream.flush()
        os.fdatasync(self.stream.fileno())
        drop_cache(self.stream)
        self.synced = self.size

    def close(self):
        """Durable before it can be published."""
        try:
            self.sync()
        finally:
            self.stream.close()


def copy_file(source, target, *, bounded, progress=None):
    """Copy ``source`` (a path or a binary stream) into the new file ``target`` in order, as
    ``Output`` writes."""
    output = Output(target, bounded)
    try:
        with source.open("rb") if hasattr(source, "open") else source as stream:
            for chunk in iter(lambda: stream.read(CHUNK), b""):
                output.write(chunk)
                if progress:
                    progress(len(chunk))
    finally:
        output.close()


class PackWriter:
    """Append objects to new packs ``pack-<stem>-<n>.zpk`` in ``directory``; ``close`` seals
    the last one and returns every pack written."""

    def __init__(self, directory, stem, *, bounded, progress=None):
        self.directory, self.stem, self.bounded = directory, stem, bounded
        self.output, self.index, self.sealed, self.written = None, [], [], set()
        self.compressor = zstandard.ZstdCompressor(level=LEVEL)
        self.progress = progress

    @property
    def name(self):
        return f"pack-{self.stem}-{len(self.sealed) + 1}.zpk"

    def add(self, sha256, byte_size, path):
        """Write the file at ``path``; returns its pack's name. ValueError when the file is
        not ``byte_size`` bytes with ``sha256``: the pack then holds a bad record and must not
        be published."""
        if sha256 in self.written:
            return self.name
        if self.output is not None and self.output.size >= PACK_MAX_BYTES:
            self._seal()
        if self.output is None:
            self.output = Output(self.directory / self.name, self.bounded)
            self.output.write(HEADER)
        offset, digest, size = self.output.size, hashlib.sha256(), 0
        with path.open("rb") as source:
            if byte_size <= INLINE_BYTES:
                data = source.read(INLINE_BYTES + 1)
                digest.update(data)
                size = len(data)
                packed = self.compressor.compress(data)
                codec, stored = (ZSTD, packed) if len(packed) < size else (NONE, data)
                self.output.write(RECORD.pack(RECORD_MAGIC, bytes.fromhex(sha256), size, codec))
                self.output.write(stored)
                if self.progress:
                    self.progress(size)
                stored_size = len(stored)
            else:
                codec, start = ZSTD, offset + RECORD.size
                header = RECORD.pack(RECORD_MAGIC, bytes.fromhex(sha256), byte_size, codec)
                self.output.write(header)
                stream = self.compressor.compressobj(size=byte_size)
                try:
                    for chunk in iter(lambda: source.read(CHUNK), b""):
                        digest.update(chunk)
                        size += len(chunk)
                        self.output.write(stream.compress(chunk))
                        if self.progress:
                            self.progress(len(chunk))
                    self.output.write(stream.flush())
                except zstandard.ZstdError as exc:
                    # The frame was declared ``byte_size`` long: the file's size changed.
                    raise ValueError("source file differs from its recorded size") from exc
                stored_size = self.output.size - start
        if size != byte_size or digest.hexdigest() != sha256:
            raise ValueError("source file differs from its recorded SHA-256 or size")
        self.index.append(ENTRY.pack(bytes.fromhex(sha256), offset, size, stored_size, codec))
        self.written.add(sha256)
        return self.name

    def _seal(self):
        index = b"".join(self.index)
        offset = self.output.size
        # A large pack's index is megabytes: written in chunks, within the flush budget.
        for start in range(0, len(index), CHUNK):
            self.output.write(index[start:start + CHUNK])
        self.output.write(TRAILER.pack(offset, len(self.index), hashlib.sha256(index).digest(),
                                       INDEX_MAGIC))
        self.output.close()
        self.sealed.append(self.directory / self.name)
        self.output, self.index = None, []

    def close(self):
        if self.output is not None:
            self._seal()
        return self.sealed


def read_index(path):
    """{sha256: Entry} from the pack's trailing index; PackError when it is damaged."""
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            if stream.read(len(HEADER)) != HEADER or size < len(HEADER) + TRAILER.size:
                raise PackError(path.name, None, "not a pack, or truncated")
            stream.seek(size - TRAILER.size)
            offset, count, digest, magic = TRAILER.unpack(stream.read(TRAILER.size))
            if magic != INDEX_MAGIC or offset + count * ENTRY.size != size - TRAILER.size:
                raise PackError(path.name, None, "trailer damaged")
            stream.seek(offset)
            data = stream.read(count * ENTRY.size)
    except OSError as exc:
        raise PackError(path.name, None, f"unreadable ({type(exc).__name__})") from exc
    if hashlib.sha256(data).digest() != digest:
        raise PackError(path.name, None, "index damaged")
    return {sha.hex(): Entry(*rest) for sha, *rest in ENTRY.iter_unpack(data)}


def read_objects(path, wanted, *, target=None, damaged=None, from_disk=False, progress=None):
    """Yield each SHA-256 in ``wanted`` once its object in ``path`` is read, decompressed and
    hashed, in file order; ``target(sha256)`` gives a path to write it to. A damaged object
    raises PackError, or with a ``damaged`` list is added to it and skipped. ``from_disk``
    first drops the file's cached pages (clean once written), so the disk's bytes are read."""
    try:
        index = read_index(path)
    except PackError as exc:
        if damaged is None:
            raise
        damaged.extend(PackError(path.name, sha, exc.reason) for sha in wanted)
        return
    with path.open("rb") as stream:
        if from_disk:
            drop_cache(stream)
        try:
            for sha in sorted(wanted, key=lambda sha: index[sha].offset if sha in index else -1):
                try:
                    if sha not in index:
                        raise PackError(path.name, sha, "not in the pack")
                    _read_one(stream, path.name, sha, index[sha], target, progress)
                except PackError as exc:
                    if damaged is None:
                        raise
                    damaged.append(exc)
                    continue
                yield sha
        finally:
            drop_cache(stream)


def _read_one(stream, pack, sha256, entry, target, progress):
    stream.seek(entry.offset)
    header = stream.read(RECORD.size)
    if (len(header) != RECORD.size or RECORD.unpack(header)
            != (RECORD_MAGIC, bytes.fromhex(sha256), entry.byte_size, entry.codec)):
        raise PackError(pack, sha256, "record header differs from the index")
    output = target(sha256).open("wb") if target else None
    try:
        digest, size, remaining = hashlib.sha256(), 0, entry.stored_size
        decompressor = zstandard.ZstdDecompressor().decompressobj() if entry.codec else None
        while remaining:
            chunk = stream.read(min(CHUNK, remaining))
            if not chunk:
                raise PackError(pack, sha256, "truncated")
            remaining -= len(chunk)
            try:
                data = decompressor.decompress(chunk) if decompressor else chunk
            except zstandard.ZstdError as exc:
                raise PackError(pack, sha256, "cannot be decompressed") from exc
            size += len(data)
            if size > entry.byte_size:
                break
            digest.update(data)
            if output:
                output.write(data)
            if progress:
                progress(len(chunk))
        if size != entry.byte_size or digest.hexdigest() != sha256:
            raise PackError(pack, sha256, "content differs from its SHA-256")
    finally:
        if output:
            output.close()

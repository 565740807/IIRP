"""Table fingerprints read bounded ranges from one snapshot. Version 2 reads heap block
ranges in block order and hashes the multiset of rows; version 1 (backups made before it)
reads primary-key ranges and hashes exactly like one whole-table read in key order."""
import hashlib
import importlib.util
import struct
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from iirp.config import settings
from psycopg import sql
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
BATCH = 4
BLOCKS = 1


def connect(url, database, **options):
    return psycopg.connect(host=url.host, port=url.port, user=url.username,
                           password=url.password, dbname=database, **options)


@pytest.fixture
def isolated(monkeypatch):
    url = make_url(settings().database_url)
    database = "iirp_v1_test_fingerprint_" + uuid.uuid4().hex[:10]
    admin = connect(url, "postgres", autocommit=True)
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    monkeypatch.setenv("IIRP_DATABASE_URL",
                       url.set(database=database).render_as_string(hide_password=False))
    settings.cache_clear()
    spec = importlib.util.spec_from_file_location("fingerprints_" + uuid.uuid4().hex,
                                                  ROOT / "scripts/backup.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    monkeypatch.setattr(backup, "FINGERPRINT_BATCH_ROWS", BATCH)
    monkeypatch.setattr(backup, "FINGERPRINT_BATCH_BLOCKS", BLOCKS)
    try:
        yield backup
    finally:
        settings.cache_clear()
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
        admin.close()


def multiset(conn, table):
    """Version 2 written out lane by lane: LtHash16 with 1024 lanes over the rows of
    ``table`` in whatever order a plain read returns them."""
    lanes, count = [0] * 1024, 0
    for (row,) in conn.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(
            sql.Identifier(table))):
        expanded = struct.unpack("<1024H", hashlib.shake_256(row.encode()).digest(2048))
        lanes = [(lane + value) % 65536 for lane, value in zip(lanes, expanded)]
        count += 1
    return {"count": count, "lthash": hashlib.sha256(struct.pack("<1024H", *lanes)).hexdigest()}


def whole_table_fingerprints(conn):
    """The previous reading, kept as the reference: one sorted statement per table."""
    conn.execute("SET LOCAL cursor_tuple_fraction = 1.0")
    result = {}
    tables = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
    ).fetchall()
    for (table,) in tables:
        keys = conn.execute(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=ANY(i.indkey) "
            "WHERE i.indrelid=%s::regclass AND i.indisprimary ORDER BY a.attnum", (table,),
        ).fetchall()
        ordering = (sql.SQL(",").join(sql.Identifier(key[0]) for key in keys) if keys
                    else sql.SQL("to_jsonb(t)::text"))
        fingerprint, count = hashlib.sha256(), 0
        with conn.cursor(name="reference_" + uuid.uuid4().hex) as cursor:
            cursor.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY {}").format(
                sql.Identifier(table), ordering))
            for (row,) in cursor:
                payload = row.encode()
                fingerprint.update(len(payload).to_bytes(8, "big"))
                fingerprint.update(payload)
                count += 1
        result[table] = {"count": count, "sha256": fingerprint.hexdigest()}
    return result


TABLES = (
    "CREATE TABLE int_key(id bigint PRIMARY KEY, payload text)",
    # Application UUIDs are stored as text; ordering follows the column's collation.
    "CREATE TABLE text_uuid_key(id varchar(36) PRIMARY KEY, payload jsonb)",
    "CREATE TABLE native_uuid_key(id uuid PRIMARY KEY, at timestamptz, amount numeric)",
    "CREATE TABLE composite_key(series text, day date, close numeric, PRIMARY KEY (series, day))",
    # Key declared out of column order: rows are still ordered by column position.
    "CREATE TABLE reversed_key(a int, b text, note text, PRIMARY KEY (b, a))",
    # A key with its own collation (feed groups use "C"): ranges compare as the order sorts.
    'CREATE TABLE collated_key(code varchar(32) COLLATE "C" PRIMARY KEY, n int)',
    "CREATE TABLE no_key(label text, value int)",
)


def fill(conn, rows):
    for statement in TABLES:
        conn.execute(statement)
    conn.execute("INSERT INTO int_key SELECT n, repeat('x', n %% 7) FROM generate_series(1,%s) n",
                 (rows,))
    conn.execute(
        "INSERT INTO text_uuid_key SELECT md5(n::text)::uuid::text, jsonb_build_object('n', n,"
        " 'Body', repeat('wide ', 50)) FROM generate_series(1,%s) n", (rows,))
    conn.execute(
        "INSERT INTO native_uuid_key SELECT md5('u' || n)::uuid,"
        " timestamptz '2026-11-01 09:30:00.123456+00' + n * interval '1 second', n / 3.0"
        " FROM generate_series(1,%s) n", (rows,))
    conn.execute(
        "INSERT INTO composite_key SELECT CASE WHEN n %% 2 = 0 THEN 'Ab' ELSE 'aB' END,"
        " date '2026-01-01' + n, n FROM generate_series(1,%s) n", (rows,))
    conn.execute("INSERT INTO reversed_key SELECT n %% 3, 'k' || (n / 3), 'n' || n"
                 " FROM generate_series(1,%s) n", (rows,))
    conn.execute("INSERT INTO collated_key SELECT CASE n %% 3 WHEN 0 THEN 'a' WHEN 1 THEN 'B'"
                 " ELSE '_' END || n, n FROM generate_series(1,%s) n", (rows,))
    # Repeated rows have equal JSON text; their mutual order does not change the hash.
    conn.execute("INSERT INTO no_key SELECT 'same', n %% 2 FROM generate_series(1,%s) n", (rows,))


@pytest.mark.parametrize("rows", [0, 1, BATCH - 1, BATCH, BATCH + 1, 3 * BATCH, 3 * BATCH + 1])
def test_ranges_hash_exactly_like_one_whole_table_read(isolated, rows):
    with isolated.connection() as conn:
        fill(conn, rows)
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        reference = whole_table_fingerprints(conn)
        assert isolated.table_fingerprints(conn, excluded=(), version=1) == reference
    assert {facts["count"] for facts in reference.values()} == {rows}


def test_each_range_statement_reads_at_most_one_batch(isolated):
    with isolated.connection() as conn:
        fill(conn, 3 * BATCH + 2)
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for table in ("int_key", "text_uuid_key", "native_uuid_key", "composite_key",
                      "reversed_key", "collated_key"):
            keys = conn.execute(
                "SELECT a.attname, format_type(a.atttypid, NULL) FROM pg_index i "
                "JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=ANY(i.indkey) "
                "WHERE i.indrelid=%s::regclass AND i.indisprimary ORDER BY a.attnum", (table,),
            ).fetchall()
            sizes = [len(conn.execute(query, params).fetchall())
                     for query, params in isolated._key_ranges(conn, table, keys)]
            assert sizes == [BATCH, BATCH, BATCH, 2], table


def test_rows_written_between_key_ranges_do_not_change_the_snapshot_fingerprint(isolated):
    with isolated.connection() as conn:
        fill(conn, 3 * BATCH)
    with isolated.connection() as conn:
        before = isolated.table_fingerprints(conn, excluded=(), version=1)
    writer = isolated.connection(autocommit=True)
    reader = isolated.connection()
    reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    reader.execute("SELECT 1 FROM int_key LIMIT 1")  # the snapshot starts here
    execute, ranges = reader.execute, []

    def concurrent(query, params=None, **kwargs):
        text = query.as_string(reader) if isinstance(query, sql.Composable) else query
        if "OFFSET" in text:
            ranges.append(text)
            if len(ranges) == 2:
                # Between the first two ranges of the first table; later tables follow.
                writer.execute("INSERT INTO int_key VALUES (0, 'early'), (1000, 'late')")
                writer.execute("DELETE FROM int_key WHERE id IN (2, 7)")
                writer.execute("UPDATE text_uuid_key SET payload = '{}'")
                writer.execute("DELETE FROM composite_key")
        return execute(query, params, **kwargs)

    reader.execute = concurrent
    try:
        during = isolated.table_fingerprints(reader, excluded=(), version=1)
    finally:
        reader.close()
    assert len(ranges) > 2
    assert during == before
    with isolated.connection() as conn:
        after = isolated.table_fingerprints(conn, excluded=(), version=1)
    changed = {table for table in before if after[table] != before[table]}
    assert changed == {"int_key", "text_uuid_key", "composite_key"}
    writer.close()


@pytest.mark.parametrize("rows", [0, 1, 3 * BATCH + 1, 600])
def test_version_2_hashes_the_rows_of_every_block_range(isolated, rows):
    with isolated.connection() as conn:
        fill(conn, rows)
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        reference = {table: multiset(conn, table) for (table,) in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()}
        assert isolated.table_fingerprints(conn, excluded=()) == reference
        if rows == 600:
            blocks = conn.execute("SELECT pg_relation_size('int_key') / 8192").fetchone()[0]
            assert blocks > 2, "the table must span several block ranges"
    assert {facts["count"] for facts in reference.values()} == {rows}


def changed_fingerprint(isolated, change):
    with isolated.connection() as conn:
        conn.execute(change)
        fingerprint = isolated.table_fingerprints(conn, excluded=())["facts"]
        conn.rollback()
    return fingerprint


def test_version_2_sees_each_changed_added_missing_or_repeated_row(isolated):
    with isolated.connection() as conn:
        # Rows of several blocks; each row is also stored twice, as rows can be in a table
        # without a key.
        conn.execute("CREATE TABLE facts(label text, n int, body text)")
        conn.execute("INSERT INTO facts SELECT 'r', n % 40, repeat('x', 900)"
                     " FROM generate_series(0, 79) n")
    with isolated.connection() as conn:
        original = isolated.table_fingerprints(conn, excluded=())["facts"]
    assert original["count"] == 80
    changes = {
        "changed": "UPDATE facts SET body = body || 'y'"
                   " WHERE ctid = (SELECT min(ctid) FROM facts)",
        "added": "INSERT INTO facts VALUES ('r', 40, repeat('x', 900))",
        "missing": "DELETE FROM facts WHERE ctid = (SELECT max(ctid) FROM facts)",
        "repeated": "INSERT INTO facts SELECT * FROM facts WHERE n = 7 LIMIT 1",
        # Same number of rows: one row stored three times instead of another one twice.
        "repeated_for_another": "DELETE FROM facts WHERE ctid = (SELECT max(ctid) FROM facts"
                                " WHERE n = 8); INSERT INTO facts SELECT * FROM facts"
                                " WHERE n = 7 LIMIT 1",
        # Same number of rows: a pair of equal rows replaced by another pair.
        "pair_for_another": "UPDATE facts SET n = 40 WHERE n = 9",
    }
    fingerprints = {name: changed_fingerprint(isolated, change) for name, change in changes.items()}
    assert {name: facts["count"] - original["count"] for name, facts in fingerprints.items()} == {
        "changed": 0, "added": 1, "missing": -1, "repeated": 1, "repeated_for_another": 0,
        "pair_for_another": 0}
    digests = {facts["lthash"] for facts in fingerprints.values()}
    assert len(digests) == len(changes) and original["lthash"] not in digests


def test_version_2_does_not_depend_on_row_order_or_place(isolated):
    with isolated.connection() as conn:
        fill(conn, 600)
        conn.execute("CREATE TABLE copied (LIKE int_key)")
        conn.execute("INSERT INTO copied SELECT * FROM int_key ORDER BY id DESC")
    with isolated.connection() as conn:
        original = isolated.table_fingerprints(conn, excluded=())
    assert original["copied"] == original["int_key"]
    with isolated.connection() as conn:
        # Rows move to other blocks and back into a different order; content is unchanged.
        conn.execute("UPDATE int_key SET payload = payload || '!' WHERE id % 3 = 0")
        conn.execute("UPDATE int_key SET payload = left(payload, -1) WHERE id % 3 = 0")
        conn.execute("UPDATE text_uuid_key SET payload = payload")
    with isolated.connection() as conn:
        moved = isolated.table_fingerprints(conn, excluded=())
    assert moved == original


def test_each_version_2_statement_reads_one_block_range_in_block_order(isolated):
    """Guard: fingerprint reads do not follow an index or sort a table."""
    with isolated.connection() as conn:
        fill(conn, 600)
        conn.execute("ANALYZE")
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for (table,) in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall():
            blocks = conn.execute("SELECT pg_relation_size(%s::regclass) / 8192",
                                  (table,)).fetchone()[0]
            ranges = list(isolated._block_ranges(conn, table))
            assert len(ranges) == max(blocks, 1), table
            seen = 0
            for number, (query, params) in enumerate(ranges):
                plan = [line for (line,) in conn.execute(sql.SQL("EXPLAIN ") + query, params)]
                assert plan[0].split(" on ")[0] in {"Tid Range Scan", "Seq Scan"}, plan
                assert len(plan) == 2, plan
                rows = conn.execute(query, params).fetchall()
                blocks_read = {block for (block,) in conn.execute(
                    sql.SQL("SELECT DISTINCT (ctid::text::point)[0]::int FROM {} t"
                            " WHERE ctid >= %s::tid").format(sql.Identifier(table))
                    + (sql.SQL(" AND ctid < %s::tid") if len(params) == 2 else sql.SQL("")),
                    params)}
                assert blocks_read <= {number}, table
                seen += len(rows)
            assert seen == conn.execute(sql.SQL("SELECT count(*) FROM {}").format(
                sql.Identifier(table))).fetchone()[0]


def test_rows_written_between_block_ranges_do_not_change_the_snapshot_fingerprint(
        isolated, monkeypatch):
    with isolated.connection() as conn:
        fill(conn, 600)
    with isolated.connection() as conn:
        before = isolated.table_fingerprints(conn, excluded=())
    writer = isolated.connection(autocommit=True)
    reader = isolated.connection()
    reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    reader.execute("SELECT 1 FROM int_key LIMIT 1")  # the snapshot starts here
    original, ranges = isolated._block_ranges, []

    def concurrent(conn, table):
        for number, item in enumerate(original(conn, table)):
            if table == "int_key" and number == 1:
                # Between the first two ranges of a table; later tables follow.
                writer.execute("INSERT INTO int_key VALUES (0, 'early'), (1000, 'late')")
                writer.execute("DELETE FROM int_key WHERE id IN (2, 7, 590)")
                writer.execute("UPDATE int_key SET payload = 'moved' WHERE id > 300")
                writer.execute("UPDATE text_uuid_key SET payload = '{}'")
                writer.execute("DELETE FROM composite_key")
            ranges.append(table)
            yield item

    monkeypatch.setattr(isolated, "_block_ranges", concurrent)
    try:
        during = isolated.table_fingerprints(reader, excluded=())
    finally:
        reader.close()
        monkeypatch.setattr(isolated, "_block_ranges", original)
    assert ranges.count("int_key") > 2
    assert during == before
    with isolated.connection() as conn:
        after = isolated.table_fingerprints(conn, excluded=())
    changed = {table for table in before if after[table] != before[table]}
    assert changed == {"int_key", "text_uuid_key", "composite_key"}
    writer.close()


@pytest.mark.slow
def test_whole_table_sort_exceeds_a_statement_timeout_the_ranges_stay_within(isolated,
                                                                             monkeypatch):
    # Wide rows in random key order, like Insider filing versions: one whole-table sort
    # spills the JSON text to disk, while each range sorts only its batch (version 1) or
    # reads its blocks without sorting (version 2).
    monkeypatch.setattr(isolated, "FINGERPRINT_BATCH_ROWS", 500)
    monkeypatch.setattr(isolated, "FINGERPRINT_BATCH_BLOCKS", 4096)
    with isolated.connection() as conn:
        conn.execute("CREATE TABLE wide(id varchar(36) PRIMARY KEY, body text)")
        conn.execute(
            "INSERT INTO wide SELECT md5(n::text)::uuid::text,"
            " (SELECT string_agg(md5(n || '-' || k), '') FROM generate_series(1, 48) k)"
            " FROM generate_series(1, 150000) n")
        conn.execute("ANALYZE wide")
    with isolated.connection() as conn:
        conn.execute("SET LOCAL cursor_tuple_fraction = 1.0")
        with conn.cursor(name="first_row") as cursor:
            cursor.execute("SELECT to_jsonb(t)::text FROM wide t ORDER BY id")
            started = time.perf_counter()
            cursor.fetchone()  # waits for the whole-table sort
            sort_ms = (time.perf_counter() - started) * 1000
    timeout_ms = int(sort_ms / 2)
    assert timeout_ms >= 100, "the fixture must take a measurable sort"
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        reference = whole_table_fingerprints(conn)
        conn.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
        with pytest.raises(psycopg.errors.QueryCanceled):
            whole_table_fingerprints(conn)
    with isolated.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
        assert isolated.table_fingerprints(conn, excluded=(), version=1) == reference
        assert isolated.table_fingerprints(conn, excluded=())["wide"]["count"] == 150000


def test_source_objects_are_listed_in_key_order_when_read_in_block_order(isolated):
    with isolated.connection() as conn:
        conn.execute("CREATE TABLE source_object(sha256 varchar(64) PRIMARY KEY,"
                     " relative_path text, byte_size int)")
        conn.execute("INSERT INTO source_object SELECT encode(sha256(n::text::bytea), 'hex'),"
                     " 'objects/' || n, n FROM generate_series(1, 500) n")
        conn.execute("ANALYZE source_object")
        listed = conn.execute(
            "SELECT sha256, relative_path, byte_size FROM source_object ORDER BY sha256"
        ).fetchall()
        assert isolated.source_objects(conn) == listed
        assert [row[0] for row in listed] != [row[0] for row in conn.execute(
            "SELECT sha256 FROM source_object")], "the table must not be stored in hash order"

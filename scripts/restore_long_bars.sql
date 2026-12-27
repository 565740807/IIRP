-- Put back long-term daily bars that a whole-range answer holding a truncated history
-- deleted, from a copy of the database restored from a dump taken before the loss.
--
-- Run on that copy; it prints a self-contained script for the database to repair:
--   psql -X -At -v ON_ERROR_STOP=1 -v symbols=KVUE,ABC -f restore_long_bars.sql > restore.sql
--   psql -X -v ON_ERROR_STOP=1 -f restore.sql
-- The printed script runs in one transaction under the long-term price lock
-- (``long_prices.lock``), so no fetch of a series runs meanwhile. For each named series
-- with the same symbol and security it adds the saved sessions no bar holds (bars saved
-- since are kept), merges the saved gap notes for sessions still without a bar, recounts
-- ``details.records`` with ``first_bar`` and ``last_bar``, moves ``start_date`` back to
-- the saved one if later, and advances the generation so analysis copies are rebuilt. A
-- second run changes nothing. It ends by listing each series' bars and any named series
-- it did not find.
SELECT format($script$BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(831099707593218711);
CREATE TEMP TABLE restore_payload ON COMMIT DROP AS
SELECT * FROM jsonb_to_recordset(%L::jsonb) AS p(symbol text, security_id text,
    start_date date, details jsonb, bars jsonb);
CREATE TEMP TABLE restore_series ON COMMIT DROP AS
SELECT t.id, p.start_date, p.details, p.bars
FROM restore_payload p JOIN long_price_series t
    ON t.symbol = p.symbol AND t.security_id = p.security_id;
INSERT INTO long_price_bar (cache_id, session_date, open, high, low, close, volume,
                            dividends, splits, status, reason)
SELECT r.id, b.session_date, b.open, b.high, b.low, b.close, b.volume, b.dividends,
       b.splits, b.status, b.reason
FROM restore_series r JOIN long_price_series t ON t.id = r.id,
     jsonb_to_recordset(r.bars) AS b(session_date date, open numeric, high numeric,
         low numeric, close numeric, volume numeric, dividends numeric, splits numeric,
         status text, reason text)
WHERE b.session_date >= t.retain_from
ON CONFLICT (cache_id, session_date) DO NOTHING;
CREATE TEMP TABLE restore_gaps ON COMMIT DROP AS
SELECT t.id, notes.key, ARRAY(
    SELECT DISTINCT day FROM jsonb_array_elements_text(
        coalesce(t.details -> notes.key, '[]') || coalesce(r.details -> notes.key, '[]')) AS day
    WHERE day >= t.retain_from::text AND NOT EXISTS (
        SELECT FROM long_price_bar b WHERE b.cache_id = t.id AND b.session_date = day::date)
    ORDER BY day) AS days
FROM restore_series r JOIN long_price_series t ON t.id = r.id,
     (VALUES ('missing_dates'), ('accepted_missing_dates')) AS notes(key);
CREATE TEMP TABLE restore_merged ON COMMIT DROP AS
SELECT t.id, least(t.start_date, r.start_date) AS start_date, t.details || jsonb_build_object(
    'records', (SELECT count(*) FROM long_price_bar b WHERE b.cache_id = t.id),
    'first_bar', (SELECT min(b.session_date)::text FROM long_price_bar b WHERE b.cache_id = t.id),
    'last_bar', (SELECT max(b.session_date)::text FROM long_price_bar b WHERE b.cache_id = t.id),
    'missing_dates', to_jsonb(missing.days),
    'accepted_missing_dates', to_jsonb(ARRAY(
        SELECT day FROM unnest(accepted.days) AS day WHERE day = ANY(missing.days) ORDER BY day)),
    'invalid_dates', coalesce((
        SELECT jsonb_object_agg(note.key, note.value)
        FROM jsonb_each(coalesce(r.details -> 'invalid_dates', '{}')) AS note
        WHERE note.key >= t.retain_from::text AND NOT EXISTS (
            SELECT FROM long_price_bar b WHERE b.cache_id = t.id
            AND b.session_date = note.key::date)), '{}')
        || coalesce(t.details -> 'invalid_dates', '{}')) AS details
FROM restore_series r JOIN long_price_series t ON t.id = r.id
JOIN restore_gaps missing ON missing.id = t.id AND missing.key = 'missing_dates'
JOIN restore_gaps accepted ON accepted.id = t.id AND accepted.key = 'accepted_missing_dates';
UPDATE long_price_series t
SET start_date = m.start_date, details = m.details, generation = t.generation + 1
FROM restore_merged m
WHERE t.id = m.id AND (t.start_date IS DISTINCT FROM m.start_date OR t.details <> m.details);
SELECT t.symbol, count(b.session_date) AS bars, min(b.session_date) AS first,
       max(b.session_date) AS last, t.start_date, t.details -> 'records' AS records, t.generation
FROM restore_series r JOIN long_price_series t ON t.id = r.id
LEFT JOIN long_price_bar b ON b.cache_id = t.id
GROUP BY t.symbol, t.start_date, t.details, t.generation ORDER BY t.symbol;
SELECT p.symbol AS not_found FROM restore_payload p
WHERE NOT EXISTS (SELECT FROM long_price_series t
                  WHERE t.symbol = p.symbol AND t.security_id = p.security_id);
COMMIT;
$script$, coalesce(jsonb_agg(jsonb_build_object(
    'symbol', s.symbol, 'security_id', s.security_id, 'start_date', s.start_date,
    'details', s.details, 'bars', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
            'session_date', b.session_date, 'open', b.open, 'high', b.high, 'low', b.low,
            'close', b.close, 'volume', b.volume, 'dividends', b.dividends,
            'splits', b.splits, 'status', b.status, 'reason', b.reason)
            ORDER BY b.session_date), '[]')
        FROM long_price_bar b WHERE b.cache_id = s.id))
    ORDER BY s.symbol), '[]'))
FROM long_price_series s
WHERE s.symbol = ANY(string_to_array(:'symbols', ','));

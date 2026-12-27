"""Conservative cross-accession matches shared by all filing writers."""

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from iirp.insider.common import FILING_DATE_ONLY, _uid
from iirp.messages import msg
from iirp.models import AmendmentRelation, Filing, FilingVersion, Issuer, TransactionEvent

# Matched facts read by one statement: each is a whole row, a random read when not cached, and
# a batch's matches can be several times its own facts (one trade filed by many owners).
LOAD_ROWS = 200

# Compare complete documents at their original precision. A date-only observation
# has two-decimal source numbers; only comparisons involving it use that precision.
# Filings of one trade share an owner, or both report it as held indirectly in the same way,
# or an entity (or spouse) reports it as its own and who controls it as held indirectly: the
# same trade leaves both with the same holding, to the share. That last kind needs a holding
# before the trade as well: two people buying the same lot in an offering then hold the same.
_PAIRS = text(r"""
WITH scope AS MATERIALIZED (
  SELECT DISTINCT issuer_id, transaction_date FROM transaction_event WHERE id = ANY(:ids)
), facts AS MATERIALIZED (
  SELECT e.issuer_id, e.transaction_date, e AS event,
         jsonb_build_array(e.data ->> 'table', e.data ->> 'security_title',
           e.transaction_code, e.trade_direction, round(e.trade_shares, 2)) AS match_key
  FROM scope s JOIN transaction_event e USING (issuer_id, transaction_date)
  JOIN filing f ON f.accession = e.accession AND f.visible
  WHERE e.status IN ('CURRENT', 'NEEDS_REVIEW') AND e.data ->> 'form' NOT LIKE '%/A'
), repeated AS MATERIALIZED (
  SELECT array_agg(event) AS events FROM facts
  GROUP BY issuer_id, transaction_date, match_key
  HAVING count(DISTINCT (event).accession) > 1
)
SELECT n.id AS left_id, o.id AS right_id
FROM repeated g
CROSS JOIN LATERAL unnest(g.events) n
CROSS JOIN LATERAL unnest(g.events) o
CROSS JOIN LATERAL (
  SELECT n.data ->> 'accepted_at_basis' = 'filing_date' AS date_only,
         CASE WHEN n.shares_after ~ '^[0-9]+(\.[0-9]+)?$'
              THEN n.shares_after::numeric END AS holding,
         lower(btrim(n.data ->> 'nature_of_ownership')) AS nature
) np
CROSS JOIN LATERAL (
  SELECT o.data ->> 'accepted_at_basis' = 'filing_date' AS date_only,
         CASE WHEN o.shares_after ~ '^[0-9]+(\.[0-9]+)?$'
              THEN o.shares_after::numeric END AS holding,
         lower(btrim(o.data ->> 'nature_of_ownership')) AS nature
) op
WHERE o.issuer_id = n.issuer_id AND o.transaction_date = n.transaction_date
 AND o.accession < n.accession
 AND (o.data ->> 'table') IS NOT DISTINCT FROM (n.data ->> 'table')
 AND (o.data ->> 'security_title') IS NOT DISTINCT FROM (n.data ->> 'security_title')
 AND o.transaction_code IS NOT DISTINCT FROM n.transaction_code
 AND o.trade_direction IS NOT DISTINCT FROM n.trade_direction
 AND (CASE WHEN np.date_only OR op.date_only THEN round(n.trade_shares, 2)
           ELSE n.trade_shares END) IS NOT DISTINCT FROM
     (CASE WHEN np.date_only OR op.date_only THEN round(o.trade_shares, 2)
           ELSE o.trade_shares END)
 AND (CASE WHEN np.date_only OR op.date_only THEN round(n.reported_price, 2)
           ELSE n.reported_price END) IS NOT DISTINCT FROM
     (CASE WHEN np.date_only OR op.date_only THEN round(o.reported_price, 2)
           ELSE o.reported_price END)
 AND (CASE WHEN np.date_only OR op.date_only THEN round(np.holding, 2)
           ELSE np.holding END) IS NOT DISTINCT FROM
     (CASE WHEN np.date_only OR op.date_only THEN round(op.holding, 2)
           ELSE op.holding END)
 AND (np.holding IS NOT NULL OR n.shares_after IS NOT DISTINCT FROM o.shares_after)
 AND (
   (o.ownership_type IS NOT DISTINCT FROM n.ownership_type
    AND o.owner_ids ?| ARRAY(SELECT jsonb_array_elements_text(n.owner_ids)))
   OR (
     n.data ->> 'table' = 'I' AND n.transaction_code IN ('P', 'S')
     AND ((n.transaction_code = 'P' AND n.trade_direction = 'A')
          OR (n.transaction_code = 'S' AND n.trade_direction = 'D'))
     AND n.trade_shares > 0 AND n.reported_price > 0
     AND jsonb_array_length(n.owner_ids) > 0 AND jsonb_array_length(o.owner_ids) > 0
     AND ((
       n.ownership_type = 'I' AND o.ownership_type = 'I'
       AND np.holding >= 0 AND op.holding >= 0
       AND ((np.holding > 0 AND op.holding > 0) OR EXISTS (
         SELECT 1 FROM jsonb_array_elements(n.data -> 'footnotes') a,
                       jsonb_array_elements(o.data -> 'footnotes') b
         WHERE a ->> 'text' = b ->> 'text' AND length(a ->> 'text') >= 80
           AND a ->> 'text' ~* '(held (directly |of record )?by|directly held by|general partner of)'
       ))
       AND nullif(np.nature, '') = op.nature
     ) OR (
       ((n.ownership_type = 'D' AND o.ownership_type = 'I' AND op.nature <> '')
        OR (n.ownership_type = 'I' AND o.ownership_type = 'D' AND np.nature <> ''))
       AND np.holding > CASE WHEN n.transaction_code = 'P' THEN n.trade_shares ELSE 0 END
     ))
     AND NOT EXISTS (
       SELECT 1 FROM jsonb_array_elements(n.data -> 'footnotes') a,
                     jsonb_array_elements(o.data -> 'footnotes') b
       WHERE a ->> 'text' = b ->> 'text'
         AND a ->> 'text' ~* ('\m(pro[ -]rata (portion|share|interest)|'
                            'proportional (portion|share|interest)|'
                            'one[ -](half|third|quarter) interest)\M')
     )
   )
 )
""")


def lock_issuers(s, issuer_ids):
    """Serialize filing writers in issuer order without blocking FK KEY SHARE locks."""
    # SQLAlchemy renders key_share=True without read=True as FOR NO KEY UPDATE.
    s.execute(select(Issuer.id).where(Issuer.id.in_(set(issuer_ids)))
              .order_by(Issuer.id).with_for_update(key_share=True)).all()


def _components(pairs, protected):
    graph = {}
    for left, right in pairs:
        if left in protected or right in protected:
            continue
        graph.setdefault(left, set()).add(right)
        graph.setdefault(right, set()).add(left)
    while graph:
        pending, component = [next(iter(graph))], set()
        while pending:
            node = pending.pop()
            if node in component:
                continue
            component.add(node)
            pending.extend(graph.pop(node, ()))
        yield component


def _groups(pairs, protected, events, eligible):
    neighbors = {}
    for left, right in pairs:
        neighbors.setdefault(left, set()).add(right)
        neighbors.setdefault(right, set()).add(left)
    for component in _components(pairs, protected):
        # Identical lines within a filing do not establish a correspondence.
        if len({events[i].accession for i in component}) != len(component):
            continue
        while component:
            winner = min(component, key=lambda i: (
                i not in eligible,
                events[i].data.get('accepted_at_basis') == FILING_DATE_ONLY,
                events[i].accession, events[i].row_key, i))
            copies = component & neighbors[winner]
            yield events[winner], copies
            # A rounded observation may match two different precise documents.
            # Only direct matches to a representative are excluded, never a path.
            component -= copies | {winner}


def _review_only_for_duplicates(event, relations):
    """Never promote an amendment or another independently questionable observation."""
    data = event.data
    return (event.status == 'NEEDS_REVIEW' and event.owner_ids
            and not data.get('form', '').endswith('/A')
            and data.get('action_category') != 'needs_review'
            and bool(relations)
            and all(r.action == 'UNCONFIRMED_DUPLICATE' for r in relations))


def flag_duplicates(s, event_ids, *, apply=True, restore=True) -> set[str]:
    """Keep one observation per direct-match group; return changed event ids.

    Call after lock_issuers (ordered FOR NO KEY UPDATE), inside the fenced transaction,
    after flushing facts.
    This function never publishes feed revisions or changes reader/notification state.
    """
    if not event_ids:
        return set()
    pairs = s.execute(_PAIRS, {'ids': list(event_ids)}).all()
    ids = {identifier for pair in pairs for identifier in pair}
    if not ids:
        return set()
    ordered = sorted(ids)
    events = {e.id: e for start in range(0, len(ordered), LOAD_ROWS)
              for e in s.scalars(select(TransactionEvent)
              .where(TransactionEvent.id.in_(ordered[start:start + LOAD_ROWS]))
              .execution_options(populate_existing=True))}
    relations = list(s.scalars(select(AmendmentRelation).where(or_(
        AmendmentRelation.original_event_id.in_(ids),
        AmendmentRelation.amended_event_id.in_(ids)))))
    # Explicit decisions remain authoritative, including an ADD decision that says
    # these economically identical observations are independent transactions.
    protected = {identifier for r in relations if 'resolution' in r.evidence
                 for identifier in (r.original_event_id, r.amended_event_id)}
    urls = dict(s.execute(select(Filing.accession, func.coalesce(
        func.nullif(Filing.index_url, ''), FilingVersion.data['source_url'].astext))
        .join(FilingVersion, FilingVersion.id == Filing.current_version)
        .where(Filing.accession.in_({e.accession for e in events.values()}))).all())
    eligible = {e.id for e in events.values() if e.status == 'CURRENT' or (
        restore and _review_only_for_duplicates(e, [r for r in relations
            if e.id in (r.original_event_id, r.amended_event_id)]))}
    changes, rows = {}, []
    for winner, copies in _groups(pairs, protected, events, eligible):
        if restore and winner.id in eligible and winner.status == 'NEEDS_REVIEW':
            changes[winner.id] = 'CURRENT'
        for identifier in sorted(copies):
            event = events[identifier]
            if event.status == 'CURRENT':
                changes[identifier] = 'NEEDS_REVIEW'
            rows.append({'id': _uid('possible-duplicate', winner.id, identifier),
                         'accession': event.accession, 'original_event_id': winner.id,
                         'amended_event_id': identifier, 'action': 'UNCONFIRMED_DUPLICATE',
                         'evidence': {'reason': msg('insider.amendment.possible_duplicate'),
                                      'source_url': urls[event.accession]}})
    if not apply:
        return set(changes)
    if rows:
        s.execute(insert(AmendmentRelation).values(rows)
                  .on_conflict_do_nothing(index_elements=[AmendmentRelation.id]))
    for status in set(changes.values()):
        s.execute(update(TransactionEvent).where(TransactionEvent.id.in_(
            [i for i, value in changes.items() if value == status])).values(status=status))
    return set(changes)

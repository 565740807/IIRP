"""Entity history snapshots with SQL paging and immutable observation rows.

The large ordered index stays in PostgreSQL. Python only receives the requested
page and small summary metadata; later source/amendment changes do not alter it.
"""

import uuid
from collections import defaultdict
from dataclasses import fields
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import (
    Date,
    Numeric,
    String,
    case,
    cast,
    column,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, aggregate_order_by

from iirp.db import READ_ONLY
from iirp.guest import capped
from iirp.insider.prices import (
    issuer_code,
    issuer_code_context,
    kept_class,
    quote_symbol,
    share_classes,
)
from iirp.insider.splits import in_today_shares, plain
from iirp.insider.tickers import corrected, normalized_ticker
from iirp.market import predecessors
from iirp.messages import UserError, msg
from iirp.models import (
    FeedSession,
    Filing,
    FilingOwner,
    FilingVersion,
    Issuer,
    Owner,
    TransactionEvent,
    now,
)
from iirp.models.insider import FIRST_OWNER, JOINT_ROWS, LATER_OWNERS, SHOWN_ROWS
from iirp.sec.ownership import OwnershipRow


def _entity_index(s, statement, filters, companies, page=None):
    """Freeze source rows and whole-range totals together, then check local prices."""
    values = statement.cte("entity_rows")
    valid = values.c.status == "CURRENT"
    keys = [values.c.table, values.c.security_title, values.c.currency, values.c.code]
    owner_ids = func.jsonb_array_elements_text(values.c.owner_ids).table_valued("value").render_derived().lateral("owner_ids")
    relationship = FilingOwner.relationship
    person = (relationship["is_director"].astext.in_(["1", "true"]) | relationship["is_officer"].astext.in_(["1", "true"]))
    institution = relationship["entity_type"].astext == "institution"
    # The transaction stays a single joint filing row, but a person's page
    # counts only that subject. Company history counts all reported subjects.
    owner_scope = owner_ids.c.value == filters["id"] if filters["kind"] in {"owner", "person"} else true()
    owner_counts = (select(*keys,
        func.count(func.distinct(owner_ids.c.value)).label("owner_count"),
        func.count(func.distinct(case((person, owner_ids.c.value)))).label("person_count"),
        func.count(func.distinct(case((institution, owner_ids.c.value)))).label("institution_count"))
        .select_from(values).join(owner_ids, owner_scope).outerjoin(FilingOwner, (FilingOwner.version_id == values.c.version_id) & (FilingOwner.owner_id == owner_ids.c.value)).group_by(*keys).subquery("owner_counts"))
    groups = (
        select(
            *keys,
            func.min(values.c.kind).label("kind"),
            func.count().label("rows"),
            func.count().filter(~valid).label("review_rows"),
            func.count().filter(~valid & (values.c.shares.is_not(None) | values.c.price.is_not(None))).label("reported_value_review_rows"),
            func.count().filter(~valid & values.c.shares.is_(None) & values.c.price.is_(None)).label("missing_source_value_rows"),
            func.count().filter(valid & values.c.shares.is_not(None)).label("known_shares_rows"),
            func.count().filter(valid & values.c.amount.is_not(None)).label("known_price_rows"),
            func.count().filter(valid & values.c.amount.is_(None)).label("missing_price_rows"),
            cast(func.sum(values.c.shares).filter(valid), String).label("shares"),
            cast(func.sum(values.c.amount).filter(valid), String).label("known_amount"),
        )
        .group_by(*keys)
        .subquery("entity_summary")
    )
    summary = (
        select(
            func.coalesce(
                func.jsonb_agg(
                    func.jsonb_build_object(
                        *[part for key in groups.c.keys() for part in (key, groups.c[key])]
                        , "owner_count", owner_counts.c.owner_count,
                        "person_count", owner_counts.c.person_count,
                        "institution_count", owner_counts.c.institution_count,
                        "unknown_owner_count", owner_counts.c.owner_count - owner_counts.c.person_count - owner_counts.c.institution_count
                    )
                ),
                literal([], JSONB),
            )
        )
        .select_from(groups).outerjoin(owner_counts, (groups.c.table.is_not_distinct_from(owner_counts.c.table)) & (groups.c.security_title.is_not_distinct_from(owner_counts.c.security_title)) & (groups.c.currency.is_not_distinct_from(owner_counts.c.currency)) & (groups.c.code.is_not_distinct_from(owner_counts.c.code)))
        .scalar_subquery()
    )
    # One line per side for the page headline: open-market purchases (P) and
    # sales (S) of Table I, with distinct owners, shares and known amounts.
    side = case(((values.c.table == "I") & (values.c.code == "P"), "buy"),
                ((values.c.table == "I") & (values.c.code == "S"), "sell"))
    side_totals = (select(side.label("side"), func.count().label("rows"),
                          cast(func.sum(values.c.shares), String).label("shares"),
                          cast(func.sum(values.c.amount), String).label("known_amount"),
                          func.count().filter(values.c.amount.is_(None)).label("missing_price_rows"),
                          func.count(func.distinct(values.c.currency)).label("currencies"),
                          func.min(values.c.currency).label("currency"))
                   .where(valid, side.is_not(None)).group_by(side).subquery("side_totals"))
    side_owners = (select(side.label("side"), func.count(func.distinct(owner_ids.c.value)).label("owners"))
                   .select_from(values).join(owner_ids, owner_scope)
                   .where(valid, side.is_not(None)).group_by(side).subquery("side_owners"))
    headline = (
        select(func.coalesce(func.jsonb_agg(func.jsonb_build_object(
            "side", side_totals.c.side, "rows", side_totals.c.rows, "shares", side_totals.c.shares,
            "known_amount", side_totals.c.known_amount, "missing_price_rows", side_totals.c.missing_price_rows,
            "currencies", side_totals.c.currencies, "currency", side_totals.c.currency,
            "owners", func.coalesce(side_owners.c.owners, 0))), literal([], JSONB)))
        .select_from(side_totals).outerjoin(side_owners, side_owners.c.side == side_totals.c.side)
        .scalar_subquery()
    )
    refs = func.coalesce(
        func.jsonb_agg(
            aggregate_order_by(
                func.jsonb_build_array(
                    values.c.id,
                    values.c.version_id,
                    values.c.row_key,
                    values.c.status,
                    values.c.replaces_id,
                ),
                values.c.sort_date.desc().nulls_last(),
                values.c.id.desc(),
            )
        ),
        literal([], JSONB),
    )
    headline_prices = func.coalesce(
        func.jsonb_agg(func.jsonb_build_object(
            "transaction_code", values.c.code,
            "transaction_date", values.c.transaction_date,
            "trade_shares", cast(values.c.shares, String),
            "reported_price", cast(values.c.price, String),
            "issuer_ticker", values.c.issuer_ticker,
            "filing_ticker", values.c.filing_ticker,
            "id", values.c.id,
            "issuer_id", values.c.issuer_id,
            "shares_after", values.c.shares_after,
            "version_id", values.c.version_id,
            "owner_ids", values.c.owner_ids,
            "currency", values.c.currency,
        )).filter(valid & side.is_not(None)), literal([], JSONB),
    )
    metadata = literal(filters, JSONB).op("||")(
        func.jsonb_build_object("total", func.count(), "summary", summary, "headline", headline, "companies", companies,
                               "transaction_start", func.min(values.c.transaction_date), "transaction_end", func.max(values.c.transaction_date),
                               "filings", func.count(func.distinct(values.c.accession)),
                               "headline_prices", headline_prices)
    )
    # The first immutable index can cover a large, explicitly requested scope.
    # Give this one statement a bounded construction budget; subsequent page
    # reads retain the connection's short normal timeout.
    previous_timeout = s.scalar(select(func.current_setting("statement_timeout")))
    s.execute(select(func.set_config("statement_timeout", "20000", True)))
    if page is not None:
        metadata, references = s.execute(
            select(metadata, _index_slice(refs, *page)).select_from(values)
        ).one()
        s.execute(select(func.set_config("statement_timeout", previous_timeout, True)))
        _check_headline(s, metadata)
        return metadata, references

    identifier = str(uuid.uuid4())
    metadata = s.scalar(
        insert(FeedSession).from_select(
            [FeedSession.id, FeedSession.revision_ids, FeedSession.filters, FeedSession.expires_at],
            select(
                literal(identifier), refs, metadata,
                literal(capped(s, now() + timedelta(hours=12)))
            ).select_from(values),
        ).returning(FeedSession.filters)
    )
    s.execute(select(func.set_config("statement_timeout", previous_timeout, True)))
    _check_headline(s, metadata)
    s.execute(update(FeedSession).where(FeedSession.id == identifier).values(filters=metadata))
    return identifier


def _index_slice(refs, offset, limit):
    return func.jsonb_path_query_array(refs, cast(f"$[{offset} to {offset + limit - 1}]", JSONPATH))


def _check_headline(s, metadata):
    """Freeze checked amounts and shares in today's shares for the whole range, retaining the
    counts. A trade whose price fails the check or that is worth more than its company
    (``overview.size_checked``) is left out of the amount."""
    from iirp.insider.common import _date
    from iirp.insider.overview import priced
    from iirp.insider.typed import decimal_value

    rows = metadata.pop("headline_prices")
    for row in rows:
        row["transaction_date"] = _date(row["transaction_date"])
        for key in ("reported_price", "trade_shares"):
            row[key] = decimal_value(row[key])
    priced(s, rows)
    for total in metadata["headline"]:
        code = "P" if total["side"] == "buy" else "S"
        trades = [row for row in rows if row["transaction_code"] == code]
        # Shares added up in today's shares (``_priced`` put each row in them).
        shares = [row["trade_shares"] for row in trades if row["trade_shares"] is not None]
        if shares:
            total["shares"] = plain(sum(shares))
        total["known_amount"] = _text(_known_amount(trades))
        excluded = sum(row["mismatch"] for row in trades)
        total["price_mismatch_rows"] = excluded
        total["message"] = (
            msg("insider.headline_price_excluded", count=excluded) if excluded else None
        )
    metadata["net"], metadata["net_currency"] = _net(rows)
    metadata["people"] = [] if metadata["kind"] in {"owner", "person"} else _people(s, rows)


def _known_amount(trades):
    """The headline's amount: filed prices that pass the check (estimates belong to the
    overview); None when no trade has one."""
    amounts = [row["amount"] for row in trades
               if not row["mismatch"] and row["reported_price"] is not None
               and row["amount"] is not None]
    return sum(amounts) if amounts else None


def _text(value):
    return None if value is None else str(value)


def _net(trades):
    """(purchases less sales, currency) of these trades. A side without trades is zero; the net
    is unknown (None) when a side's trades have no known amount or are in several currencies."""
    currencies = {row["currency"] or "USD" for row in trades}
    if len(currencies) != 1:
        return None, None
    sides = [[row for row in trades if row["transaction_code"] == code] for code in ("P", "S")]
    bought, sold = [_known_amount(side) if side else 0 for side in sides]
    net = None if bought is None or sold is None else bought - sold
    return _text(net), currencies.pop()


def _people(s, trades):
    """Each filer's purchases and sales among the headline's trades, the largest net first and
    the unknown last. A joint filing counts for each of its filers, so the people's amounts can
    add up to more than the headline's. Names and roles are the filer's latest trade's."""
    from iirp.insider.overview import _owner_views

    grouped = defaultdict(list)
    for row in trades:
        for owner in dict.fromkeys(row["owner_ids"] or []):
            grouped[owner].append(row)
    latest = {owner: max(own, key=lambda row: (row["transaction_date"] or date.min, row["id"]))
              for owner, own in grouped.items()}
    views = _owner_views(s, {row["version_id"] for row in latest.values()})
    names = dict(s.execute(select(Owner.id, Owner.name).where(Owner.id.in_(grouped))).all()) \
        if grouped else {}
    people = []
    for owner, own in grouped.items():
        filed = views[latest[owner]["version_id"]].get(owner, {"name": owner, "roles": []})
        net, currency = _net(own)
        people.append({
            "id": owner,
            "name": filed["name"] if filed["name"] != owner else names.get(owner) or owner,
            "roles": filed["roles"],
            "buy": _person_side(own, "P"), "sell": _person_side(own, "S"),
            "net": net, "currency": currency,
            "last_date": latest[owner]["transaction_date"].isoformat()
            if latest[owner]["transaction_date"] else None,
        })
    return sorted(people, key=lambda item: (
        item["net"] is None, -abs(Decimal(item["net"] or 0)), item["name"], item["id"]))


def _person_side(trades, code):
    own = [row for row in trades if row["transaction_code"] == code]
    return {"rows": len(own), "known_amount": _text(_known_amount(own)),
            "missing_price_rows": sum(row["reported_price"] is None for row in own),
            "price_mismatch_rows": sum(row["mismatch"] for row in own)}


def _company_options(kind, identifier, visible, parts):
    """All locally observed companies; freeze with the page index in one statement."""
    if kind in {"company", "issuer"}:
        statement = (
            select(TransactionEvent.issuer_id, TransactionEvent.version_id)
            .join(Filing, Filing.accession == TransactionEvent.accession)
            .where(TransactionEvent.status.in_(visible), Filing.visible.is_(True))
        )
        # The newest version of each company the page merges (itself and its predecessors).
        versions = [_latest_company_version(statement.where(part), f"entity_company_versions_{n}")
                    for n, part in enumerate(parts)]
        latest = versions[0] if len(versions) == 1 else union_all(
            *[version.select() for version in versions]).subquery("entity_company_versions")
    else:
        latest = _latest_filer_versions(identifier)
    # Extract source metadata only once per company, after choosing its version.
    companies = (
        select(
            latest.c.issuer_id,
            FilingVersion.data["issuer_name"].astext.label("name"),
            FilingVersion.data["issuer_ticker"].astext.label("ticker"),
        )
        .select_from(latest)
        .join(FilingVersion, FilingVersion.id == latest.c.version_id)
        .subquery("entity_companies")
    )
    return (
        select(
            func.coalesce(
                func.jsonb_agg(
                    aggregate_order_by(
                        func.jsonb_build_object(
                            "issuer_id",
                            companies.c.issuer_id,
                            "name",
                            companies.c.name,
                            "ticker",
                            func.nullif(func.upper(func.trim(companies.c.ticker)), "NONE"),
                            "issuer_ticker_raw",
                            companies.c.ticker,
                        ),
                        companies.c.issuer_id,
                    )
                ),
                literal([], JSONB),
            )
        )
        .select_from(companies)
        .scalar_subquery()
    )


def _latest_company_version(statement, name="entity_company_versions"):
    """One company's newest row by acceptance, rows without an acceptance time last. The
    dated rows are read newest first from the (issuer, acceptance) index; ordering them as
    ``accepted_at DESC NULLS LAST`` instead walks every company's newest rows by acceptance
    until this company's first (tens of thousands of rows, read cold from the disk)."""
    dated = (statement.where(TransactionEvent.accepted_at.is_not(None))
             .add_columns(literal(0).label("rank"))
             .order_by(TransactionEvent.accepted_at.desc(), TransactionEvent.id.desc()).limit(1))
    undated = (statement.where(TransactionEvent.accepted_at.is_(None))
               .add_columns(literal(1).label("rank"))
               .order_by(TransactionEvent.id.desc()).limit(1))
    both = union_all(dated.subquery().select(), undated.subquery().select()).subquery()
    return (select(both.c.issuer_id, both.c.version_id).order_by(both.c.rank).limit(1)
            .subquery(name))


def _latest_filer_versions(identifier):
    """Each company's newest row of one filer in a visible filing (by acceptance, rows
    without one last, then by id), read without visiting every row the filer ever filed.

    The rows naming the filer first come from ``ix_event_first_owner``: a skip from one of
    the filer's companies to the next, then each company's range from its newest entry until
    a row of a visible filing (hidden filings found through ``ix_filing_hidden``). The rows
    naming the filer later, in joint filings only, come from ``ix_event_later_owners``; the
    newest of both is each company's."""
    row = TransactionEvent
    # Literal SQL, as the indexes are written (each statement reads transaction_event alone).
    first, shown = literal_column(FIRST_OWNER), text(SHOWN_ROWS)
    hidden = select(Filing.accession).where(Filing.accession == row.accession,
                                            Filing.visible.is_not(True))
    following = (select(row.issuer_id).where(first == literal(identifier), shown)
                 .order_by(row.issuer_id).limit(1))
    issuers = select(following.scalar_subquery().label("issuer_id")).cte(
        "entity_issuers", recursive=True)
    issuers = issuers.union_all(
        select(following.where(row.issuer_id > issuers.c.issuer_id).scalar_subquery())
        .where(issuers.c.issuer_id.is_not(None)))
    columns = (row.issuer_id, row.accepted_at, row.id, row.version_id)
    newest = (select(*columns)
              .where(first == literal(identifier), row.issuer_id == issuers.c.issuer_id, shown,
                     ~hidden.exists())
              .order_by(row.accepted_at.desc().nulls_last(), row.id.desc())
              .limit(1)
              .lateral("entity_first_rows"))
    joint = select(*columns).where(
        literal_column(LATER_OWNERS).op("@>")(literal([identifier], JSONB)), text(JOINT_ROWS),
        ~hidden.exists())
    rows = union_all(select(newest).select_from(issuers).join(newest, true()), joint).subquery(
        "entity_filer_rows")
    return (select(rows.c.issuer_id, rows.c.version_id)
            .distinct(rows.c.issuer_id)
            .order_by(rows.c.issuer_id, rows.c.accepted_at.desc().nulls_last(), rows.c.id.desc())
            .subquery("entity_company_versions"))


# Filing contents one statement reads: each is a few pages of its own, 76 of them have
# taken over 5 s from a busy disk.
VERSIONS = 20


def _immutable_rows(s, references):
    from iirp.insider.common import _date, _instant
    from iirp.insider.facts import _row_data
    from iirp.insider.views import _compact_row, _event_view

    if not references:
        return []
    version_ids = list({reference[1] for reference in references})
    versions = {}
    for start in range(0, len(version_ids), VERSIONS):
        for version in s.execute(
            select(
                FilingVersion.id,
                FilingVersion.accession,
                FilingVersion.data["rows"].label("rows"),
                FilingVersion.data["owners"].label("owners"),
                FilingVersion.data["issuer_cik"].astext.label("issuer_cik"),
                FilingVersion.data["issuer_name"].astext.label("issuer_name"),
                FilingVersion.data["issuer_ticker"].astext.label("issuer_ticker"),
                FilingVersion.data["form_type"].astext.label("form_type"),
                FilingVersion.data["raw_10b5_1_flag"].label("raw_10b5_1_flag"),
                FilingVersion.data["source_metadata"]["accepted_at"].astext.label("accepted_at"),
                FilingVersion.data["source_metadata"]["accepted_at_basis"].astext.label("basis"),
            ).where(FilingVersion.id.in_(version_ids[start:start + VERSIONS]))
        ).mappings():
            versions[version["id"]] = dict(version)
    result = []
    for identifier, version_id, row_key, status, replaces_id in references:
        version = versions.get(version_id)
        if not version:
            raise UserError("insider.snapshot.observation_missing")
        source_row = next(
            (
                row
                for row in version["rows"] or []
                if f"{row.get('table')}:{row.get('row_kind')}:{row.get('source_row_index')}"
                == row_key
            ),
            None,
        )
        if source_row is None:
            raise UserError("insider.snapshot.row_missing")
        row = OwnershipRow(
            **{field.name: source_row.get(field.name) for field in fields(OwnershipRow)}
        )
        owners = [SimpleNamespace(**owner) for owner in version["owners"] or []]
        observation = SimpleNamespace(
            **{
                key: version[key]
                for key in ("issuer_ticker", "issuer_name", "form_type", "raw_10b5_1_flag")
            },
            footnotes=[],
        )
        immutable = SimpleNamespace(
            id=identifier,
            issuer_id=version["issuer_cik"],
            accession=version["accession"],
            version_id=version_id,
            transaction_date=_date(source_row.get("transaction_date")),
            accepted_at=_instant(version["accepted_at"]),
            owner_ids=sorted({owner.cik for owner in owners if owner.cik}),
            status=status,
            replaces_id=replaces_id,
            data=_row_data(row, observation, owners),
        )
        if version["basis"]:
            # A fact known only by its filing date says so, as the stored fact does.
            immutable.data["accepted_at_basis"] = version["basis"]
        result.append(
            {
                **_compact_row(_event_view(immutable, snapshot_status=status, compact=True)),
                "issuer_name": version["issuer_name"],
            }
        )
    return result


def _company_ticker(s, issuer):
    """The ticker its newest filing states; without filings, SEC's codes for the CIK or
    the newest predecessor's ticker."""
    filed = s.scalar(
        select(FilingVersion.data["issuer_ticker"].astext).where(
            FilingVersion.id == select(Filing.current_version)
            .where(Filing.issuer_id == issuer.id, Filing.visible.is_(True))
            .order_by(Filing.accepted_at.desc().nulls_last(), Filing.accession.desc())
            .limit(1)
            .scalar_subquery()
        )
    )
    if filed or not (merged := predecessors.predecessors(s, issuer.id)):
        return filed
    newest = max(merged, key=lambda pair: pair[1])[0]
    return issuer.sec_tickers or s.scalar(select(Issuer.ticker).where(Issuer.id == newest))


def _replaced(identifier, kind, successor, date_basis):
    """A predecessor's page: it names the successor, whose page holds the rows."""
    return {
        "items": [],
        "data": {
            "id": identifier,
            "kind": kind,
            "items": [],
            "entity": {"id": identifier, "kind": kind, "name": successor.name,
                       "successor": {"id": successor.id, "name": successor.name}},
            "status": "REPLACED",
            "companies": [],
            "date_basis": date_basis,
            "coverage": {"status": "REPLACED", "observed_count": 0, "complete": False},
        },
    }


def _with_labels(s, person, items):
    """A person's open-market rows (table I, P or S) with their routine or opportunistic label
    that year (``iirp.insider.routine``), as the person's own."""
    from iirp.insider.routine import trade_labels

    trades = [row for row in items if row.get("table") == "I" and row.get("code") in ("P", "S")]
    labels = trade_labels(s, [([person], row.get("accepted_at")) for row in trades])
    found = {id(row): label for row, label in zip(trades, labels)}
    return [{**row, "pattern": found.get(id(row))} for row in items]


def read_entity_history(
    s,
    kind,
    identifier,
    start=None,
    end=None,
    recent_count=None,
    date_basis="transaction_date",
    cursor="",
    limit=20,
    session_id="",
    issuer_id="",
    action="all",
):
    from iirp.insider.common import ET, VISIBLE, _cik, _date, _json
    from iirp.insider.feed import _canonical_kind, _offset
    from iirp.insider.views import _summary

    action = _canonical_kind(action)

    date_basis = {"transaction": "transaction_date", "accepted": "accepted_at"}.get(
        date_basis, date_basis
    )
    recent_count = None if recent_count == 0 else recent_count
    if cursor and ":" in cursor:
        embedded, cursor = cursor.split(":", 1)
        if session_id and session_id != embedded:
            raise UserError("insider.snapshot.cursor_mismatch")
        session_id = embedded
    if kind not in {"company", "issuer", "owner", "person"}:
        raise UserError("insider.entity_kind_invalid")
    identifier = _cik(identifier)
    issuer_id = _cik(issuer_id) if issuer_id else None
    if not 1 <= limit <= 500 or date_basis not in {
        "transaction_date",
        "accepted_at",
        "accepted_date",
    }:
        raise UserError("insider.history_params_invalid")
    start, end = _date(start), _date(end)
    if start and end and start > end:
        raise UserError("common.start_after_end")
    if recent_count is not None and (type(recent_count) is not int or recent_count < 1):
        raise UserError("insider.recent_count_invalid")
    filters = {
        "purpose": "entity",
        "kind": kind,
        "id": identifier,
        "start": _json(start),
        "end": _json(end),
        "recent_count": recent_count,
        "date_basis": date_basis,
        "issuer_id": issuer_id,
        "action": action,
    }
    offset = _offset(cursor)
    company = kind in {"company", "issuer"}
    if not session_id:
        if company and (replaced := predecessors.successor(s, identifier)):
            return _replaced(identifier, kind, replaced, date_basis)
        entity = s.get(Issuer if company else Owner, identifier)
        if not entity:
            return {
                "items": [],
                "data": {
                    "id": identifier,
                    "kind": kind,
                    "items": [],
                    "entity": {"id": identifier, "kind": kind, "name": identifier},
                    "status": "NOT_FETCHED",
                    "companies": [],
                    "date_basis": date_basis,
                    "coverage": {
                        "status": "NOT_FETCHED",
                        "start_date": _json(start),
                        "end_date": _json(end),
                        "requested_count": recent_count,
                        "observed_count": 0,
                        "complete": False,
                        "message": msg("insider.history_empty"),
                    },
                    "message": msg("insider.history_empty"),
                },
            }
        ticker = _company_ticker(s, entity) if company else None
        parts = predecessors.issuer_parts(s, identifier) if company else None
        # A transaction dated after its own SEC acceptance date is kept and
        # flagged, but never orders the history or widens its date range.
        anomaly = TransactionEvent.transaction_date > cast(
            func.timezone("America/New_York", TransactionEvent.accepted_at), Date
        )
        transaction_date = case((anomaly, None), else_=TransactionEvent.transaction_date)
        sort_date = (
            transaction_date
            if date_basis == "transaction_date"
            else TransactionEvent.accepted_at
        )
        statement = (
            select(
                TransactionEvent.id,
                TransactionEvent.version_id,
                TransactionEvent.row_key,
                TransactionEvent.status,
                TransactionEvent.replaces_id,
                sort_date.label("sort_date"),
                TransactionEvent.data,
                TransactionEvent.owner_ids,
                TransactionEvent.accession,
                Issuer.ticker.label("issuer_ticker"),
                TransactionEvent.filing_ticker,
                transaction_date.label("transaction_date"),
                TransactionEvent.issuer_id,
                TransactionEvent.shares_after,
            )
            .select_from(TransactionEvent)
            .join(Filing, Filing.accession == TransactionEvent.accession)
            .join(Issuer, Issuer.id == TransactionEvent.issuer_id)
        )
        statement = statement.where(TransactionEvent.status.in_(VISIBLE), Filing.visible.is_(True))
        statement = (
            statement.where(or_(*parts))
            if company
            else statement.where(TransactionEvent.owner_ids.contains([identifier]))
        )
        if issuer_id:
            statement = statement.where(TransactionEvent.issuer_id == issuer_id)
        table, code = TransactionEvent.data["table"].astext, TransactionEvent.data["code"].astext
        if action == "buy":
            statement = statement.where(table == "I", code == "P")
        elif action == "sell":
            statement = statement.where(table == "I", code == "S")
        elif action == "focus":
            statement = statement.where((table == "II") | code.in_(["P", "S"]))
        elif action == "derivative":
            statement = statement.where(table == "II")
        elif action == "other":
            statement = statement.where((table != "II") | table.is_(None), code.not_in(["P", "S"]) | code.is_(None))
        if start:
            statement = statement.where(
                sort_date
                >= (
                    start
                    if date_basis == "transaction_date"
                    else datetime.combine(start, time.min, tzinfo=ET)
                )
            )
        if end:
            statement = (
                statement.where(sort_date <= end)
                if date_basis == "transaction_date"
                else statement.where(
                    sort_date < datetime.combine(end + timedelta(days=1), time.min, tzinfo=ET)
                )
            )
        if date_basis == "transaction_date" and (start or end):
            # The same rows (a dated row's sort date is its trade date; an undated one is out of
            # range), as a range of the (issuer, trade date) index: the expression above is no
            # index key, and without these the read takes every row of the company.
            statement = statement.where(
                TransactionEvent.transaction_date.between(start or date.min, end or date.max))
        if recent_count:
            statement = statement.order_by(
                sort_date.desc().nulls_last(), TransactionEvent.id.desc()
            ).limit(recent_count)
        selected = statement.cte("selected_facts")
        # jsonb_to_record decompresses each source data value once. Large raw XML
        # is never projected into the final index, metadata or Python objects.
        record = (
            func.jsonb_to_record(selected.c.data)
            .table_valued(
                *[
                    column(key, String)
                    for key in (
                        "table",
                        "security_title",
                        "currency",
                        "code",
                        "kind",
                        "shares",
                        "price_per_share",
                    )
                ]
            )
            .render_derived(with_types=True)
            .lateral("fields")
        )
        shares, price = cast(record.c.shares, Numeric), cast(record.c.price_per_share, Numeric)
        statement = (
            select(
                *[
                    selected.c[key]
                    for key in (
                        "id", "version_id", "row_key", "status", "replaces_id", "sort_date",
                        "owner_ids", "accession", "transaction_date",
                        "issuer_ticker", "filing_ticker", "issuer_id", "shares_after",
                    )
                ],
                record.c.table,
                record.c.security_title,
                record.c.currency,
                record.c.code,
                record.c.kind,
                shares.label("shares"),
                price.label("price"),
                (shares * price).label("amount"),
            )
            .select_from(selected)
            .join(record, true())
        )
        metadata = {
            **filters,
            "schema": "entity-index-v1",
            "summary_owner_scope": "focused_subject" if kind in {"owner", "person"}
            else "all_filing_owners",
            "as_of": now().isoformat(),
            "entity": {"id": identifier, "name": entity.name, "kind": kind,
                       "ticker": normalized_ticker(ticker), "issuer_ticker_raw": ticker},
        }
        companies = _company_options(kind, identifier, VISIBLE, parts)
        if READ_ONLY.get():
            # Return the same figures and bounded page directly from the SELECT.
            metadata, references = _entity_index(s, statement, metadata, companies,
                                                 page=(offset, limit))
        else:
            session_id = _entity_index(s, statement, metadata, companies)

    if session_id:
        saved = s.execute(
            select(FeedSession.filters, FeedSession.expires_at).where(FeedSession.id == session_id)
        ).first()
        if not saved or saved.expires_at < now() or saved.filters.get("purpose") != "entity":
            raise UserError("insider.snapshot.expired")
        metadata = saved.filters
        if any(metadata.get(key, "all" if key == "action" else None) != value
               for key, value in filters.items()):
            raise UserError("insider.snapshot.filters_changed")
        if metadata.get("schema") == "entity-index-v1":
            references = s.scalar(select(_index_slice(FeedSession.revision_ids, offset, limit))
                                  .where(FeedSession.id == session_id))
    if metadata.get("schema") == "entity-index-v1":
        items = _immutable_rows(s, references)
        total, summary, entity = metadata["total"], metadata["summary"], metadata["entity"]
    else:
        # Backwards-compatible reading of pre-upgrade snapshots until expiry.
        items = metadata["rows"][offset : offset + limit]
        total, summary = len(metadata["rows"]), _summary(metadata["rows"])
        old = s.get(Issuer if company else Owner, identifier)
        entity = {
            "id": identifier,
            "name": old.name if old else identifier,
            "kind": kind,
            "ticker": None,
        }
    from iirp.insider.views import _ticker_read_view

    sources = [(row.get("issuer_id"), row.get("issuer_ticker_raw", row.get("ticker")))
               for row in [*items, *metadata.get("companies", [])]]
    sources.append((entity["id"], entity.get("issuer_ticker_raw", entity.get("ticker"))))
    contexts = issuer_code_context(s, sources)
    items = [_ticker_read_view(row, **contexts.get(row.get("issuer_id"), {})) for row in items]
    items = in_today_shares(s, items, symbol=lambda row: quote_symbol(row.get("ticker")))
    if company:
        # A predecessor's filing keeps its own issuer and says so.
        items = [{**row, "predecessor": row.get("issuer_id") != identifier} for row in items]
    else:
        items = _with_labels(s, identifier, items)
    companies = []
    for company in metadata.get("companies", []):
        item = dict(company)
        raw = item.pop("issuer_ticker_raw", item.get("ticker"))
        context = contexts.get(item["issuer_id"], {})
        item["ticker"] = issuer_code(raw, **context)
        if raw and (item["ticker"] is None or corrected(raw, context.get("sec")) != raw):
            item["issuer_ticker_raw"] = raw
        companies.append(item)
    raw, context = entity.get("issuer_ticker_raw"), contexts.get(entity["id"], {})
    shown = corrected(raw, context.get("sec"))
    if shown:
        code = filed = issuer_code(raw, **context)
        classes = shown
        if kind == "company" and code and (code := kept_class(s, entity["id"], code)) != filed:
            classes = s.scalar(select(Issuer.sec_tickers).where(Issuer.id == entity["id"]))
        entity = {**entity, "ticker": code, "other_classes": share_classes(classes, exclude=code)}
    # The filed text stays beside a missing or SEC-corrected code.
    if entity.get("ticker") is not None and shown == raw:
        entity = {key: value for key, value in entity.items() if key != "issuer_ticker_raw"}
    return {
        "items": items,
        "data": {
            "id": identifier,
            "kind": kind,
            "name": entity["name"],
            "entity": entity,
            "items": items,
            "session_id": session_id or None,
            "as_of": metadata["as_of"],
            "total": total,
            "next_cursor": f"{session_id}:{offset + limit}" if session_id and offset + limit < total
            else None,
            "summary": summary,
            "headline": metadata.get("headline") or [],
            "net": metadata.get("net"),
            "net_currency": metadata.get("net_currency"),
            "people": metadata.get("people") or [],
            "summary_owner_scope": metadata.get("summary_owner_scope", "legacy_joint_subjects" if kind in {"owner", "person"} else "all_filing_owners"),
            "summary_note": msg("insider.summary_joint_owners") if kind in {"owner", "person"} and not metadata.get("summary_owner_scope") else None,
            "transaction_start": metadata.get("transaction_start"),
            "transaction_end": metadata.get("transaction_end"),
            "filings": metadata.get("filings"),
            "date_basis": date_basis,
            "companies": companies,
            "coverage": {
                "status": "LOCAL_OBSERVATIONS",
                "start_date": metadata.get("start"),
                "end_date": metadata.get("end"),
                "requested_count": recent_count,
                "observed_count": total,
                "complete": False,
                "message": msg("insider.history_local"),
            },
        },
    }

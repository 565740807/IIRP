"""Company/person history, transaction detail, security mapping and windows."""

from datetime import date, datetime

from sqlalchemy import select

from iirp.db import session
from iirp.insider.common import FILING_DATE_ONLY
from iirp.jobs.batch_views import batch_view
from iirp.jobs.batches import ET, _create, resolve_defaults, scope_range
from iirp.market.cache import cache_facts, price_bars
from iirp.messages import NotFoundError, UserError
from iirp.models import (
    Batch,
    LongPriceSeries,
    RequestReceipt,
    Security,
    now,
)


def entity_history(
    kind,
    entity_id,
    start_date,
    end_date,
    recent_count,
    date_basis,
    cursor,
    limit,
    issuer_id="",
    action="all",
):
    from iirp.insider.entities import read_entity_history
    from iirp.insider.feed import reading_sessions
    from iirp.models import FeedSession

    with session() as s, s.begin():
        # A first page saves the history's reading session.
        reading_sessions(s)
        # Resolve the first reading's range once. Later pages keep its frozen dates.
        if not start_date and not end_date and not recent_count:
            frozen = s.get(FeedSession, cursor.split(":")[0]) if cursor else None
            if frozen:
                start_date = frozen.filters.get("start")
                end_date = frozen.filters.get("end")
            else:
                values = resolve_defaults(s, {"kind": "sec_history"})
                start, end = scope_range(values)
                start_date, end_date = str(start), str(end)
        return read_entity_history(
            s,
            kind,
            entity_id,
            start_date,
            end_date,
            recent_count,
            date_basis,
            cursor,
            limit,
            issuer_id=issuer_id,
            action=action,
        )


def resolve_amendment(relation_id, action, original_event_id, evidence):
    from iirp.insider import records

    with session() as s, s.begin():
        return records.resolve_amendment(s, relation_id, action, original_event_id, evidence)


def transaction_detail(transaction_id, mapping_version=None, cutoff_date=None, n=5,
                       include_today=False):
    """``include_today``: a window ending today uses its provisional bar (``_with_today``)."""
    from iirp.analysis.insider_windows import _ticker_state, provider_symbol
    from iirp.analysis.transaction_windows import transaction_price_context
    from iirp.insider import records

    with session() as s:
        record = records.transaction_record(s, transaction_id)
        from iirp.models import TransactionEvent

        event = s.get(TransactionEvent, transaction_id)
        ticker = record.get("ticker")
        if ticker:
            candidates = s.scalars(
                select(Security).where(Security.symbol == ticker, Security.issuer_id.is_(None))
            ).all()
            record["securities"] += [
                {
                    "id": sec.id,
                    "symbol": sec.symbol,
                    "status": sec.status,
                    "issuer_confirmation_required": True,
                }
                for sec in candidates
            ]
        latest_mapping = event.data.get("security_mapping", {})
        history = []
        cursor = latest_mapping
        while isinstance(cursor, dict) and cursor:
            history.append({key: value for key, value in cursor.items() if key != "previous"})
            cursor = cursor.get("previous")
        latest_version = int(latest_mapping.get("version", 1)) if latest_mapping else None
        if mapping_version is not None:
            if not isinstance(mapping_version, int) or mapping_version < 1:
                raise UserError("transaction.mapping_version_invalid")
            selected = next((item for item in history if int(item.get("version", 1)) == mapping_version), None)
            if selected is None:
                raise NotFoundError("transaction.mapping_version_missing")
            mapping = selected
        else:
            mapping = latest_mapping
        record["security_mapping_history"] = history
        record["mapping_version"] = int(mapping.get("version", 1)) if mapping else None
        record["mapping_latest_version"] = latest_version
        sec = s.get(Security, mapping.get("security_id")) if mapping else None
        mapped = bool(sec and sec.status == "VERIFIED" and sec.issuer_id == event.issuer_id)
        if mapped:
            record["security_id"] = sec.id
            record["security_mapping"] = mapping
        else:
            # Without a confirmed mapping use the ticker the filing states and
            # show the values marked as pending confirmation.
            symbol = provider_symbol(ticker)
            sec = s.scalar(select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1)) if symbol else None
        state = _ticker_state(s, sec, {event.issuer_id}) if (sec or ticker) else {"status": "unavailable"}
        cache = state.pop("cache", None)
        context = {
            "status": "NO_TICKER" if not provider_symbol(ticker) and not mapped else state["status"].upper(),
            "reason": state.get("reason"),
            "ticker": sec.symbol if sec else provider_symbol(ticker),
            "identity": "confirmed" if mapped or state.get("confirmed") else "pending",
        }
        if sec and record.get("transaction_date") and record.get("accepted_at"):
            # Without a cache the windows still carry their dates; values stay empty.
            bars, cache = price_bars(s, sec.id, cache.id) if cache else ([], None)
            observation_date = date.fromisoformat(cutoff_date) if cutoff_date else None
            calendar = sec.calendar or "XNYS"
            today = _with_today(s, sec.symbol, bars, include_today and not cutoff_date)
            context.update(transaction_price_context(
                today.pop("bars", None) or bars, record["transaction_date"], record["accepted_at"],
                today=observation_date, calendar=calendar, n=n,
                filing_date_only=record.get("accepted_at_basis") == FILING_DATE_ONLY,
                provisional=today["status"] == "included",
            ))
            context["today"] = _today_status(today, context)
            context["status"] = state["status"].upper() if state["status"] != "ready" else "READY"
            context["mapping_version"] = record["mapping_version"]
            context["security_id"] = sec.id
            context["source"] = ("local_long_prices" if isinstance(cache, LongPriceSeries)
                                 else cache.provider if cache else None)
            context["price_basis"] = "SPLIT_ONLY"
            context["as_of"] = cache.fetched_at.isoformat() if cache else None
            context.update(cache_facts(cache))
            context["bars"] = _window_bars(bars, context, sec.calendar or "XNYS", n)

        if record.get("transaction_date") and record.get("accepted_at"):
            accepted = datetime.fromisoformat(record["accepted_at"]).astimezone(ET).date()
            context["disclosure_lag_calendar_days"] = (
                accepted - date.fromisoformat(record["transaction_date"])
            ).days
        return {"items": [], "data": {"transaction": record, "price_context": context}}


def _with_today(s, symbol, bars, include):
    """The today block, with ``bars`` ending with today's provisional bar when it can stand for
    today (``iirp.analysis.provisional``); only the saved quote snapshot is read."""
    from iirp.analysis import provisional
    stamp = now()
    block = provisional.idle(stamp, [bars[-1]["date"]] if bars else [])
    if block["status"] != "excluded" or not include:
        return block
    candle, reason = provisional.snapshot(s, symbol, stamp)
    extended = provisional.extend(bars, candle)
    if extended is None:
        return provisional.finish(s, block, [], [reason or "gap"], stamp)
    # ``hold_until``: how long the page may keep this read while the next quote is on its way.
    provisional.include(block, stamp, [candle])
    return {**provisional.finish(s, block, [], [], stamp), "bars": extended}


def _today_status(block, context):
    """The block as shown: ``none`` unless a window of this trade ends on today's session."""
    fields = ("baseline_date", "after_date", "day_1_date", "day_5_date", "start_date")
    ends = {part.get(field) for part in (context.get("transaction"), context.get("disclosure"),
                                         context.get("next_open")) if part for field in fields}
    if block["date"] in ends:
        return block
    return {**block, "status": "none", "state": None, "quoted_at": None, "hold_until": None}


def _window_bars(bars, context, calendar, n):
    """Daily OHLC from t−n to t+n, spanning both the trade and disclosure bases."""
    from iirp.analysis.calendar import session_window

    anchors = [date.fromisoformat(item["baseline_date"]) for item in
               (context.get("transaction"), context.get("disclosure")) if item and item.get("baseline_date")]
    if not anchors:
        return []
    first = session_window(min(anchors), n, 0, calendar)[0].isoformat()
    last = session_window(max(anchors), 0, n, calendar)[-1].isoformat()
    return [{key: bar.get(key) for key in ("date", "open", "high", "low", "close", "volume")}
            for bar in bars if first <= bar["date"] <= last and bar.get("status") == "VALID"]


def map_transaction_security(transaction_id, values):
    from iirp.insider.records import transaction_record
    from iirp.models import SecurityIdentifier, TransactionEvent

    with session() as s, s.begin():
        event = s.get(TransactionEvent, transaction_id, with_for_update=True)
        sec = s.get(Security, values["security_id"], with_for_update=True)
        if not event or not sec:
            raise NotFoundError("transaction.or_security_missing")
        if sec.status != "VERIFIED" or sec.issuer_id != event.issuer_id:
            raise UserError("transaction.security_choice_invalid")
        record = transaction_record(s, transaction_id)
        if not event.transaction_date:
            raise UserError("transaction.date_unknown")
        if (
            record.get("table") != "I"
            or str(record.get("security_title", "")).strip().casefold() != "common stock"
        ):
            raise UserError("transaction.not_common_stock")
        if sec.instrument != "EQUITY" or record.get("ticker") != sec.symbol:
            raise UserError("transaction.class_mismatch")
        identifier = s.scalar(
            select(SecurityIdentifier).where(
                SecurityIdentifier.security_id == sec.id,
                SecurityIdentifier.symbol == sec.symbol,
                SecurityIdentifier.valid_from <= event.transaction_date,
                (
                    SecurityIdentifier.valid_to.is_(None)
                    | (SecurityIdentifier.valid_to >= event.transaction_date)
                ),
            ).limit(1)
        )
        if identifier is None:
            raise UserError("transaction.identifier_missing")
        previous = event.data.get("security_mapping")
        if not (
            previous
            and previous.get("security_id") == sec.id
            and previous.get("evidence") == values["evidence"]
        ):
            event.data = {
                **event.data,
                "security_mapping": {
                    "version": int(previous.get("version", 1)) + 1 if previous else 1,
                    "security_id": sec.id,
                    "symbol": sec.symbol,
                    "evidence": values["evidence"],
                    "identifier_id": identifier.id,
                    "identifier_valid_from": identifier.valid_from.isoformat(),
                    "identifier_valid_to": (
                        identifier.valid_to.isoformat() if identifier.valid_to else None
                    ),
                    "verified_at": now().isoformat(),
                    "previous": previous,
                },
            }
    return transaction_detail(transaction_id)


def transaction_window(transaction_id, request_id):
    from iirp.analysis.calendar import (
        next_regular_open_after,
        next_session,
        reaction_session,
        session_window,
    )
    from iirp.guest import own_request_id
    from iirp.models import TransactionEvent

    with session() as s, s.begin():
        event = s.get(TransactionEvent, transaction_id)
        if not event:
            raise NotFoundError("transaction.not_found")
        sec = (
            s.get(Security, event.data.get("security_mapping", {}).get("security_id"))
            if event.data.get("security_mapping")
            else None
        )
        if not sec or sec.status != "VERIFIED" or sec.issuer_id != event.issuer_id:
            raise UserError("transaction.security_first")
        if not event.transaction_date or not event.accepted_at:
            raise UserError("transaction.dates_missing")
        # A guest's request looks up only the sandbox's own ids (``iirp.guest.own_request_id``).
        request_id = own_request_id(request_id)
        receipt = s.get(RequestReceipt, request_id)
        existing = (
            s.get(Batch, receipt.batch_id) if receipt else
            s.scalar(select(Batch).where(Batch.request_id == request_id))
        )
        if existing:
            if (existing.kind != "market_history"
                    or existing.params.get("purpose") != "insider_window"
                    or existing.params.get("transaction_id") != transaction_id):
                raise UserError("common.request_id_reused")
            # Replay the accepted scope, including legacy conservative buffers.
            # A new request may use today's planner without rewriting user history.
            return {"batch_id": existing.id, "reused": True, "batch": batch_view(s, existing)}
        left = session_window(
            next_session(event.transaction_date, sec.calendar), 5, 5, sec.calendar
        )
        right = session_window(
            date.fromisoformat(
                reaction_session(event.accepted_at, calendar=sec.calendar)["baseline_date"]
            ),
            5,
            5,
            sec.calendar,
        )
        next_open = session_window(
            next_regular_open_after(event.accepted_at, sec.calendar), 0, 4, sec.calendar
        )
        # Intraday disclosure needs the next opening's fifth session; pre-open,
        # after-close and non-session disclosure do not require an extra day.
        end = max(left[-1], right[-1], next_open[-1])
        start = min(left[0], right[0], next_open[0])
        batch, reused = _create(
            s,
            {
                "request_id": request_id,
                "kind": "market_history",
                "tickers": [sec.symbol],
                "start_date": str(start),
                "end_date": str(end),
                "purpose": "insider_window",
                "transaction_id": transaction_id,
            },
        )
        return {"batch_id": batch.id, "reused": reused, "batch": batch_view(s, batch)}

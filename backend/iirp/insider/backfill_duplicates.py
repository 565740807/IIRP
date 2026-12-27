"""One-time, idempotent duplicate repair. Stop the writer before --apply or --restore.

Preview: python -m iirp.insider.backfill_duplicates
Apply:   python -m iirp.insider.backfill_duplicates --apply
Restore: python -m iirp.insider.backfill_duplicates --restore
Recent:  add --since YYYY-MM-DD for the trades from that day on

--restore applies the repair and restores representatives reviewed only for duplicates.

Each issuer commits separately. An interrupted invocation can safely be repeated.
No feed refresh, reader state, notification or job is created by this command.
"""

import argparse
import json
from datetime import date

from sqlalchemy import select, text

from iirp.db import session
from iirp.insider.duplicates import flag_duplicates, lock_issuers
from iirp.models import Issuer, TransactionEvent


def repair_issuer(s, issuer_id, *, apply=False, restore=False, since=None):
    """Use ordered FOR NO KEY UPDATE as both writers do; the caller owns the transaction."""
    s.execute(text("SET LOCAL lock_timeout = '500ms'"))
    if apply:
        lock_issuers(s, [issuer_id])
    ids = list(s.scalars(select(TransactionEvent.id).where(
        TransactionEvent.issuer_id == issuer_id,
        *([TransactionEvent.transaction_date >= since] if since else []),
        TransactionEvent.status.in_(['CURRENT', 'NEEDS_REVIEW']))))
    return flag_duplicates(s, ids, apply=apply, restore=restore)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--restore', action='store_true')
    parser.add_argument('--since', type=date.fromisoformat)
    args = parser.parse_args()
    apply = args.apply or args.restore
    with session() as s:
        issuers = list(s.scalars(select(Issuer.id).order_by(Issuer.id)))
    total = 0
    for issuer in issuers:
        with session() as s, s.begin():
            changed = repair_issuer(s, issuer, apply=apply, restore=args.restore,
                                    since=args.since)
            total += len(changed)
        if changed:
            print(json.dumps({'issuer': issuer, 'events': len(changed),
                              'apply': apply, 'restore': args.restore}), flush=True)
    print(json.dumps({'events': total, 'issuers_scanned': len(issuers),
                      'apply': apply, 'restore': args.restore}))


if __name__ == '__main__':
    main()

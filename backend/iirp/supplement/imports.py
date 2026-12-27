"""Saved imports of every supplement kind: list, count and delete a whole paste."""
from sqlalchemy import func, select

from iirp.messages import NotFoundError
from iirp.models import SupplementImport
from iirp.supplement.kinds import kind


def import_view(s, record):
    rows = {table.__tablename__: s.scalar(select(func.count()).select_from(table)
                                          .where(table.import_id == record.id))
            for table in kind(record.kind).tables}
    return {"id": record.id, "kind": record.kind, "language": record.language,
            "created_at": record.created_at, "counts": record.counts, "rows": rows}


def list_imports(s, key):
    kind(key)
    return [import_view(s, record) for record in s.scalars(
        select(SupplementImport).where(SupplementImport.kind == key)
        .order_by(SupplementImport.created_at.desc()))]


def delete_import(s, key, import_id):
    """Delete one import and, with it, every row it saved."""
    kind(key)
    record = s.get(SupplementImport, import_id, with_for_update=True)
    if record is None or record.kind != key:
        raise NotFoundError("supplement.import_not_found")
    view = import_view(s, record)
    s.delete(record)
    s.flush()
    return view

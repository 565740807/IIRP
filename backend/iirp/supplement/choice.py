"""Which listed items a filled prompt names, and which batch of them.

The page sends what decides its ticks, not the ticked items: the list's filters, the
statuses shown, a ``base`` (``open``: the kind's open status is ticked, as when the list
opens; ``all``; ``none``) and the ids the user ``flipped`` from it. The request keeps the
same size however many items are ticked, and each flipped id is one click, so at most
``MAX_FLIPPED`` are read. The chosen items, in the list's order, are cut into batches of
the kind's ``batch`` size, so that one AI answer can cover a whole prompt; a prompt names
one batch. Saving an answer moves its items out of the open status, so with the ``open``
base the next prompt starts with the items still missing.
"""
from math import ceil

from iirp.messages import UserError

BASES = ("open", "all", "none")
# What a filled prompt tells of its batch, besides the items it names.
BATCH_FIELDS = ("batch", "batches", "batch_size", "chosen")
# Flipped ids are one click each; with the filters this keeps a request under the 16 KB
# limit of small requests (an id is up to 43 characters).
MAX_FLIPPED = 200


def chosen(items, statuses, base, flipped, open_status) -> list[dict]:
    """The listed items (of ``statuses``) that are ticked, in the list's order.

    An item is ticked by ``base`` unless its id is in ``flipped``. A flipped id that the
    list does not hold at all is no longer there to choose, and is reported."""
    flipped = set(flipped)
    if len(flipped) > MAX_FLIPPED:
        raise UserError("supplement.flipped_too_many", max=MAX_FLIPPED)
    unknown = sorted(flipped - {item["id"] for item in items})
    if unknown:
        raise UserError("supplement.gap_unknown", gaps=unknown)

    def ticked(item):
        by_base = base == "all" or (base == "open" and item["status"] == open_status)
        return by_base != (item["id"] in flipped)

    return [item for item in items if item["status"] in statuses and ticked(item)]


def batch(items, number, size) -> dict:
    """Batch ``number`` (from 1; past the last, the last) of ``items`` cut by ``size``."""
    batches = max(1, ceil(len(items) / size))
    number = min(max(number, 1), batches)
    return {"items": items[(number - 1) * size:number * size], "batch": number,
            "batches": batches, "batch_size": size, "chosen": len(items)}


def pick(items, choice, open_status, size) -> dict:
    """The batch of the items ``choice`` ticks (its ``statuses``, ``base``, ``flipped`` and
    ``batch``). None ticked is an empty batch: a save may just have filled the last ones."""
    picked = chosen(items, choice["statuses"], choice["base"], choice["flipped"], open_status)
    return batch(picked, choice["batch"], size)

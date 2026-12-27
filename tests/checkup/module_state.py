"""Module-level state of this package; see ``tests/module_state.py``."""

# (module, attribute, value at import): throttles of the scheduling rounds and process caches.
FRESH = (
    ("iirp.checkup.fetch", "_planned", 0.0),
    ("iirp.checkup.fetch", "_synced", None),
)

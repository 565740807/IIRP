"""Optional features may name tables that backups keep as structure only."""
import importlib.util
import uuid

from iirp import extensions
from iirp.config import ROOT


def test_only_declared_tables_are_structure_only(monkeypatch):
    spec = importlib.util.spec_from_file_location("backup_" + uuid.uuid4().hex,
                                                  ROOT / "scripts/backup.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    monkeypatch.setattr(extensions, "provided",
                        lambda name: ("feature_secret",) if name == "BACKUP_DATA_EXCLUDED" else ())
    assert backup.excluded_table_data() == ("guest_sandbox", "guest_usage", "guest_watchlist_item",
                                            "guest_preferences", "guest_event_set",
                                            "guest_request", "guest_ref",
                                            "guest_price_cache", "guest_price_cache_bar",
                                            "feature_secret")

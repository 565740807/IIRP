"""Every task kind, batch kind and batch purpose has a name in both languages."""

import ast
import json
from pathlib import Path
from typing import get_args

from iirp.api.schemas import AnalysisInput, CollectionInput
from iirp.extensions import installed
from iirp.jobs.registry import BATCH_PURPOSES, CORE_BATCHES, CORE_LANES

ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = ("en", "zh")


def core(language):
    return json.loads((ROOT / f"frontend/src/locales/{language}/translation.json").read_text())


def unnamed(prefix, codes, keys):
    return sorted(code for code in codes if f"{prefix}{code}" not in keys)


def test_built_in_task_kinds_are_named():
    kinds = {kind for _limit, kinds in CORE_LANES.values() for kind in kinds}
    for language in LANGUAGES:
        assert unnamed("ui.job_kind.", kinds, core(language)) == [], language


def test_feature_task_kinds_are_named_in_the_feature_entry():
    """A feature names its own kinds, loaded with its entry so any page can show them."""
    for module in installed():
        kinds = getattr(module, "JOBS", {})
        if not kinds:
            continue
        owned = ROOT / "frontend/src/features" / module.__name__.split(".")[1] / "locales"
        entry = owned / "entry-keys.json"
        prefixes = json.loads(entry.read_text()) if entry.exists() else ["ui.nav.", "ui.page."]
        assert any("ui.job_kind.".startswith(prefix) for prefix in prefixes), module.__name__
        for language in LANGUAGES:
            keys = json.loads((owned / f"{language}.json").read_text())
            assert unnamed("ui.job_kind.", kinds, keys) == [], (module.__name__, language)
            assert unnamed("ui.job_kind.", kinds, core(language)) == sorted(kinds), module.__name__


def _constants(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _constants(node.body) | _constants(node.orelse)
    return set()


def test_batch_purposes_are_registered_and_named():
    stated = set()
    for path in (ROOT / "backend/iirp").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if not isinstance(node, ast.Dict):
                continue
            # Batch parameters: a literal batch kind beside the purpose.
            entries = {key.value: value for key, value in zip(node.keys, node.values, strict=True)
                       if isinstance(key, ast.Constant)}
            if "purpose" in entries and _constants(entries.get("kind")) & CORE_BATCHES:
                stated |= _constants(entries["purpose"])
    stated |= set(get_args(AnalysisInput.model_fields["kind"].annotation))
    stated.add(CollectionInput.model_fields["purpose"].default)
    assert "insider_window" in stated
    assert sorted(stated - BATCH_PURPOSES) == []
    for language in LANGUAGES:
        keys = core(language)
        assert unnamed("ui.purpose.", BATCH_PURPOSES | CORE_BATCHES, keys) == [], language
        assert unnamed("ui.data.kind.", CORE_BATCHES, keys) == [], language

"""An SEC operation's disposable child imports neither the optional features nor pandas.

Each SEC unit starts a fresh child (``iirp.jobs.operations``); the SEC lane runs two at once
beside the worker. Importing the features (and with them pandas and its market calendars)
would more than double each child's memory and add seconds to its start.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = """
import json, sys
from iirp.jobs import operations
from tests.sec.test_sec_sources import ACCESSION, INDEX_URL, SUBMISSION_URL, index_html, submission

operations.fetch_sec = {INDEX_URL: index_html(), SUBMISSION_URL: submission()}.__getitem__
output = operations.run_request(
    {"kind": "sec_document", "target": {"index_url": INDEX_URL, "accession": ACCESSION}})
print(json.dumps({"ok": output["ok"], "complete": output["data"]["scan"]["complete"],
                  "imported": sorted(name for name in ("pandas", "exchange_calendars",
                                                       "iirp.extensions", "iirp.market.yahoo")
                                     if name in sys.modules)}))
"""


def test_sec_document_child_skips_features_and_pandas():
    result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True,
                            text=True, timeout=60,
                            env={**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}"})
    assert result.returncode == 0, result.stderr
    found = json.loads(result.stdout.strip().splitlines()[-1])
    assert found == {"ok": True, "complete": True, "imported": []}

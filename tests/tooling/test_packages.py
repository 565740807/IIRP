"""Every folder with test modules is a package.

Without ``__init__.py`` a test module is imported under its bare name, so two folders cannot both
have, say, ``test_guest.py``: the second one stops with "import file mismatch".
"""

from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]


def test_every_test_folder_is_a_package():
    folders = {path.parent for path in TESTS.rglob("test_*.py")}
    assert sorted(str(folder.relative_to(TESTS)) for folder in folders
                  if not (folder / "__init__.py").exists()) == []

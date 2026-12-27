"""The public table package: it never exports a private module's tables and imports without them.

The private repository lists the paths a public snapshot leaves out in ``.publish-exclude``; a
public snapshot has neither the list nor those paths, and the same tests check it as it is.
"""

import os
import shutil
import subprocess
import sys

import iirp.models
from iirp.config import ROOT

LISTING = ROOT / ".publish-exclude"


def excluded():
    """Paths a public snapshot leaves out; none in a public snapshot itself."""
    if not LISTING.exists():
        return []
    lines = LISTING.read_text().splitlines()
    return [path for path in (line.split("#")[0].strip().rstrip("/") for line in lines) if path]


def private_packages():
    return [path.removeprefix("backend/").replace("/", ".") for path in excluded()
            if path.startswith("backend/iirp/") and not path.endswith(".py")]


def test_public_models_export_no_private_tables():
    private = private_packages()
    assert private or not LISTING.exists()
    owners = {getattr(value, "__module__", "") for value in vars(iirp.models).values()}
    assert [owner for owner in owners
            if any(owner == package or owner.startswith(package + ".")
                   for package in private)] == []


def test_models_import_without_the_private_packages(tmp_path):
    paths = [path.removeprefix("backend/") for path in excluded() if path.startswith("backend/")]

    def ignore(directory, names):
        relative = os.path.relpath(directory, ROOT / "backend")
        return [name for name in names if name == "__pycache__"
                or os.path.normpath(os.path.join(relative, name)) in paths]

    shutil.copytree(ROOT / "backend", tmp_path / "backend", ignore=ignore)
    assert [path for path in paths if (tmp_path / "backend" / path).exists()] == []
    # Nothing of a private package is imported, and the public tables are all there.
    script = ("import sys, iirp.models\n"
              f"private = {private_packages()!r}\n"
              "loaded = [name for name in sys.modules if any(\n"
              "    name == package or name.startswith(package + '.') for package in private)]\n"
              "assert not loaded, loaded\n"
              "print(len(iirp.models.Base.metadata.tables))\n")
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True,
                            text=True,
                            env={**os.environ, "PYTHONPATH": str(tmp_path / "backend")})
    assert result.returncode == 0, result.stderr
    assert int(result.stdout) > 0

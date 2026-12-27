"""How parallel workers divide the tests (``tests/conftest.py``): files are taken in chunks, and
files that use the server-wide guest database role share one ``xdist_group``, so they run one after
another."""

import re
from pathlib import Path

from tests.conftest import CHUNK_TESTS, chunks
from tests.module_state import LONG_FILES

TESTS = Path(__file__).parent
# Making the role, connecting as it, or the ``guest_role`` fixture of tests/test_guest_role.py.
USES_ROLE = re.compile(r"dbroles\.ensure\(|dbroles\.ROLE|iirp_guest|\bguest_role\b(?!\.py)")
MARK = 'pytestmark = pytest.mark.xdist_group("guest_role")'


def test_files_using_the_guest_role_run_one_after_another():
    for path in TESTS.rglob("*.py"):
        text = path.read_text()
        if path != Path(__file__) and USES_ROLE.search(text):
            assert MARK in text, path


def test_long_files_are_divided_and_groups_stay_whole():
    long = [f"tests/a.py::test_{i}" for i in range(2 * CHUNK_TESTS + 1)]
    odd = ["tests/b.py::Group::test_one", "tests/b.py::test_two[x@y]"]
    group = [f"tests/{name}.py::test_{i}@guest_role" for name in "cd" for i in range(CHUNK_TESTS)]
    units = chunks([*long, *odd, *group])
    assert [units[test] for test in long] == [
        *["tests/a.py#0"] * CHUNK_TESTS, *["tests/a.py#1"] * CHUNK_TESTS, "tests/a.py#2"]
    assert {units[test] for test in odd} == {"tests/b.py#0"}
    assert {units[test] for test in group} == {"guest_role"}


def test_long_files_name_existing_files_and_are_divided_finer():
    for file, tests in LONG_FILES.items():
        assert (TESTS.parent / file).is_file(), file
        units = chunks([f"{file}::test_{i}" for i in range(tests + 1)])
        assert tests < CHUNK_TESTS and list(units.values()) == [f"{file}#0"] * tests + [f"{file}#1"]

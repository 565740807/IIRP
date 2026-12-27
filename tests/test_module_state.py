"""Every module-level variable a function rebinds is either reset for each test or kept."""

import ast
from pathlib import Path

import pytest

from tests.module_state import CORE_FRESH, CORE_KEPT, FRESH, KEPT, package_lists

ROOT = Path(__file__).parents[1]
BACKEND = ROOT / "backend"


def module_name(path):
    return ".".join(path.relative_to(BACKEND).with_suffix("").parts).removesuffix(".__init__")


def rebound():
    """``(module, name)`` of every ``global`` statement in the product code."""
    found = set()
    for path in (BACKEND / "iirp").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Global):
                found.update((module_name(path), name) for name in node.names)
    return found


def import_value(module, name):
    """The literal a module assigns to ``name`` at its top level."""
    path = BACKEND / (module.replace(".", "/") + ".py")
    for node in ast.parse(path.read_text()).body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == name:
            return ast.literal_eval(node.value)
    raise LookupError((module, name))


def test_each_rebound_variable_is_reset_or_kept():
    fresh = {(module, name) for module, name, _value in FRESH}
    assert not fresh & KEPT
    assert rebound() - fresh - KEPT == set()
    assert KEPT - rebound() == set()


def test_reset_values_are_the_ones_at_import():
    for module, name, value in FRESH:
        assert import_value(module, name) == value, (module, name)


def optional_packages():
    """Packages a checkout may leave out: features with an ``extension`` module and every package
    that lists its own state in ``tests/<package>/module_state.py``."""
    features = {path.parent.name for path in (BACKEND / "iirp").glob("*/extension.py")}
    return features | set(package_lists())


def test_shared_lists_name_no_optional_package():
    entries = {(module, name) for module, name, _value in CORE_FRESH} | CORE_KEPT
    named = {module.split(".")[1] for module, _name in entries}
    assert named & optional_packages() == set()


def test_a_package_lists_only_its_own_modules():
    for package, lists in package_lists().items():
        entries = {(module, name) for module, name, _value in getattr(lists, "FRESH", ())}
        for module, name in entries | getattr(lists, "KEPT", set()):
            assert module.split(".")[:2] == ["iirp", package], (package, module, name)


def publish_exclusions():
    """The paths the public snapshot leaves out; only the private repository has this list."""
    listing = ROOT / ".publish-exclude"
    if not listing.exists():
        pytest.skip("the public tree has no exclusion list")
    lines = (line.split("#", 1)[0].strip() for line in listing.read_text().splitlines())
    return [line for line in lines if line]


def excluded(path, exclusions):
    """Whether the public snapshot leaves out ``path`` (relative to the repository root)."""
    return any(path == rule.rstrip("/") or (rule.endswith("/") and path.startswith(rule))
               for rule in exclusions)


def module_path(module):
    """The repository path of a backend module."""
    path = BACKEND / module.replace(".", "/")
    found = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
    return found.relative_to(ROOT).as_posix()


def test_shared_lists_name_no_file_the_public_tree_leaves_out():
    exclusions = publish_exclusions()
    entries = {(module, name) for module, name, _value in CORE_FRESH} | CORE_KEPT
    left_out = {(module, name) for module, name in entries
                if excluded(module_path(module), exclusions)}
    assert left_out == set()


def test_a_package_list_ships_with_its_package():
    exclusions = publish_exclusions()
    for package in package_lists():
        lists = f"tests/{package}/module_state.py"
        assert excluded(lists, exclusions) == excluded(f"backend/iirp/{package}/", exclusions), (
            package)

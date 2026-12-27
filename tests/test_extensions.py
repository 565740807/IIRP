"""Conflicting optional registrations fail before they can override each other."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from iirp import extensions
from iirp.messages import UserError


def handler(*_):
    return None


def test_empty_registries(monkeypatch):
    monkeypatch.setattr(extensions, "installed", lambda: ())
    assert extensions.jobs() == {}
    assert extensions.routers() == []
    assert extensions.schedules() == []


@pytest.mark.parametrize("dependency", ["python", "executable"])
def test_missing_runtime_dependency_fails_before_accepting_work(monkeypatch, dependency):
    module = SimpleNamespace(__name__="synthetic.extension", PYTHON_DEPENDENCIES=("synthetic_library",),
                             EXECUTABLE_DEPENDENCIES=("synthetic-command",))
    monkeypatch.setattr(extensions, "installed", lambda: (module,))
    def importing(name):
        if dependency == "python":
            raise ModuleNotFoundError(name)
    monkeypatch.setattr(extensions.importlib, "import_module", importing)
    monkeypatch.setattr(extensions.shutil, "which", lambda _name: None)
    with pytest.raises(UserError) as error:
        extensions.validate_runtime_dependencies()
    assert error.value.code == "extensions.dependency_missing"
    assert error.value.params == {"module": "synthetic.extension",
                                  "dependency": "synthetic_library" if dependency == "python" else "synthetic-command"}


def test_satisfied_runtime_dependencies_and_empty_installation(monkeypatch):
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(__name__="synthetic.extension", PYTHON_DEPENDENCIES=("json",),
                        EXECUTABLE_DEPENDENCIES=("python",)),
    ))
    extensions.validate_runtime_dependencies()
    monkeypatch.setattr(extensions, "installed", lambda: ())
    extensions.validate_runtime_dependencies()


def test_web_and_worker_reject_missing_dependencies_before_database_setup(monkeypatch):
    import asyncio

    from iirp.api.app import app, lifespan
    from iirp.jobs import worker

    def missing():
        raise UserError("extensions.dependency_missing", module="synthetic", dependency="synthetic")
    monkeypatch.setattr(extensions, "validate_runtime_dependencies", missing)
    with pytest.raises(UserError, match="extensions.dependency_missing"):
        worker.main()
    async def start_web():
        async with lifespan(app):
            pytest.fail("Incomplete runtime accepted work")
    with pytest.raises(UserError, match="extensions.dependency_missing"):
        asyncio.run(start_web())


def test_jobs_preserve_order_and_shared_lane_within_owner(monkeypatch):
    first = SimpleNamespace(JOBS={"alpha": ("shared", handler, "a"),
                                  "beta": ("shared", handler, "b")})
    second = SimpleNamespace(JOBS={"gamma": ("other", handler, "c")})
    monkeypatch.setattr(extensions, "installed", lambda: (first, second))
    assert list(extensions.jobs()) == ["alpha", "beta", "gamma"]
    assert extensions.jobs()["beta"] is first.JOBS["beta"]


@pytest.mark.parametrize(("kind", "lane", "conflict", "key"), [
    ("alpha", "other", "job", "alpha"),
    ("beta", "shared", "lane", "shared"),
])
def test_job_conflicts(monkeypatch, kind, lane, conflict, key):
    first = SimpleNamespace(JOBS={"alpha": ("shared", handler, "a")})
    second = SimpleNamespace(JOBS={kind: (lane, handler, "b")})
    monkeypatch.setattr(extensions, "installed", lambda: (first, second))
    with pytest.raises(UserError) as error:
        extensions.jobs()
    assert error.value.code == "extensions.registration_conflict"
    assert error.value.params == {"registration": conflict, "key": key}


def test_jobs_cannot_take_over_core_kinds(monkeypatch):
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(JOBS={"core_kind": ("own", handler, "a")}),
    ))
    assert list(extensions.jobs({"other_kind"})) == ["core_kind"]
    with pytest.raises(UserError) as error:
        extensions.jobs({"core_kind"})
    assert error.value.params == {"registration": "job", "key": "core_kind"}

def router(path, methods=("GET",)):
    result = APIRouter()
    result.add_api_route(path, handler, methods=list(methods))
    return result


@pytest.mark.parametrize("within_module", [True, False])
def test_duplicate_route_matcher_ignores_parameter_name(monkeypatch, within_module):
    first, second = router("/extra/{id}"), router("/extra/{key}")
    modules = ((SimpleNamespace(ROUTERS=(first, second)),) if within_module else
               (SimpleNamespace(ROUTERS=(first,)), SimpleNamespace(ROUTERS=(second,))))
    monkeypatch.setattr(extensions, "installed", lambda: modules)
    with pytest.raises(UserError) as error:
        extensions.routers()
    assert error.value.params == {"registration": "route", "key": "GET /extra/{key}"}


def test_route_conflict_with_mounted_core_route(monkeypatch):
    app = FastAPI()
    app.include_router(router("/api/example/{id}", ("GET", "POST")))
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(ROUTERS=(router("/api/example/{name}", ("POST",)),)),
    ))
    with pytest.raises(UserError, match="extensions.registration_conflict"):
        extensions.routers(app.routes)


def test_routes_preserve_distinct_methods_and_converters(monkeypatch):
    routes = (router("/extra/{id}", ("GET",)), router("/extra/{key}", ("POST",)),
              router("/extra/{id:int}", ("GET",)), router("/extra/fixed", ("GET",)))
    monkeypatch.setattr(extensions, "installed", lambda: (SimpleNamespace(ROUTERS=routes),))
    assert extensions.routers() == list(routes)


def test_nested_router_prefixes_are_part_of_the_matcher(monkeypatch):
    nested = APIRouter()
    nested.include_router(router("/items/{id}", ("GET", "POST")), prefix="/api/extra")
    duplicate = router("/api/extra/items/{name}", ("POST",))
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(ROUTERS=(nested, duplicate)),
    ))
    with pytest.raises(UserError, match="extensions.registration_conflict"):
        extensions.routers()


def test_duplicate_websocket_route(monkeypatch):
    first, second = APIRouter(), APIRouter()
    first.add_api_websocket_route("/socket/{id}", handler)
    second.add_api_websocket_route("/socket/{name}", handler)
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(ROUTERS=(first, second)),
    ))
    with pytest.raises(UserError, match="extensions.registration_conflict"):
        extensions.routers()


def test_operation_specs_cannot_bypass_the_fence_or_expand_the_deadline(monkeypatch):
    spec = extensions.JobSpec("remote", "title", operation=handler, persist=handler)
    owner = SimpleNamespace(JOBS={"extra": spec})
    monkeypatch.setattr(extensions, "installed", lambda: (owner,))
    assert extensions.job_specs() == {"extra": spec}
    assert tuple(spec) == ("remote", None, "title")
    for changes in ({"persist": None}, {"handler": handler}, {"timeout": 111}):
        arguments = {"operation": handler, "persist": handler, **changes}
        with pytest.raises(UserError, match="extensions.registration_conflict"):
            extensions.JobSpec("remote", "title", **arguments)


def test_polls_marked_first_come_before_the_applications_own(monkeypatch):
    def poll(key, **more):
        return extensions.PollSpec(key, "maintenance", handler, handler, handler, **more)

    late, first = poll("late"), poll("first", first=True)
    monkeypatch.setattr(extensions, "provided",
                        lambda name: (late, first) if name == "SOURCE_POLLS" else ())
    own = (poll("own"), poll("other"))
    assert extensions.polls(own) == [first, *own, late]


def test_provided_capabilities_have_stable_order_and_reject_duplicate_ids(monkeypatch):
    first, second = SimpleNamespace(key="first"), SimpleNamespace(key="second")
    monkeypatch.setattr(extensions, "installed", lambda: (
        SimpleNamespace(EXTRA=(first,)), SimpleNamespace(EXTRA=(second,)),
    ))
    assert extensions.provided("EXTRA") == (first, second)
    assert extensions.provided("MISSING") == ()
    second.key = "first"
    with pytest.raises(UserError, match="extensions.registration_conflict"):
        extensions.provided("EXTRA")


def test_worker_ticks_isolate_failure_and_reset_coordinator_state(monkeypatch):
    calls = []
    stamp = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: stamp[0])
    def plan(state):
        calls.append(("plan", state))
        return False
    def broken(state):
        calls.append(("broken", state))
        raise ValueError("synthetic tick failure")
    monkeypatch.setattr(extensions, "installed", lambda: (SimpleNamespace(
        PLANNERS=(extensions.TickSpec("source", plan, 2, True),),
        WORKER_TICKS=(extensions.TickSpec("other", broken, 30),),
    ),))
    ticks = extensions.WorkerTicks()
    ticks.run()
    assert calls == [("plan", True), ("broken", None)]
    ticks.run()
    assert len(calls) == 2
    stamp[0] += 2
    ticks.run()
    assert calls[-1] == ("plan", False)
    extensions.WorkerTicks().run()
    assert calls[-2:] == [("plan", True), ("broken", None)]


def test_source_health_and_data_projection_share_one_declaration(monkeypatch):
    spec = extensions.SourceSpec("extra", False, providers=("remote_a", "remote_b"), project=lambda s: {"saved": s})
    monkeypatch.setattr(extensions, "installed", lambda: (SimpleNamespace(SOURCES=(spec,)),))
    assert extensions.sources() == {"remote_a": spec, "remote_b": spec}
    assert extensions.source_data("read-transaction", "extra") == {"saved": "read-transaction"}
    monkeypatch.setattr(extensions, "installed", lambda: ())
    assert extensions.sources() == {}
    from iirp.messages import NotFoundError
    with pytest.raises(NotFoundError):
        extensions.source_data(None, "extra")


def test_each_migration_directory_has_one_head():
    from alembic.script import ScriptDirectory

    # Two heads in one directory are a fork that ``upgrade heads`` would apply silently.
    script = ScriptDirectory.from_config(extensions.alembic_config())
    heads = {}
    for revision in script.get_heads():
        directory = str(Path(script.get_revision(revision).path).parent)
        heads.setdefault(directory, []).append(revision)
    assert {directory: len(found) for directory, found in heads.items()} == {
        str(Path(directory)): 1 for directory in extensions.version_locations()}

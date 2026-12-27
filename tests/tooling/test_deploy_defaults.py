import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_installs_run_in_production_mode_unless_overridden():
    compose = (ROOT / "deploy/compose.yaml").read_text()
    # One shared environment block feeds both the web and the worker service.
    assert re.findall(r"^\s+IIRP_MODE: (.+)$", compose, re.M) == ["${IIRP_MODE:-production}"]
    for name in ("web", "worker"):
        assert re.search(r"^    environment:(?: |\n      <<: )\*app-env$",
                         service(compose, name), re.M)


def test_env_template_documents_the_development_override():
    template = (ROOT / "deploy/.env.example").read_text()
    assert "# IIRP_MODE=development" in template
    assert not re.search(r"^IIRP_MODE=", template, re.M)


def test_every_service_caps_its_container_log():
    compose = (ROOT / "deploy/compose.yaml").read_text()
    services = re.split(r"^\S", compose.split("\nservices:\n", 1)[1], maxsplit=1, flags=re.M)[0]
    names = re.findall(r"^  ([\w-]+):$", services, re.M)
    blocks = re.split(r"^  [\w-]+:$", services, flags=re.M)[1:]
    assert {"postgres", "web", "worker"} <= set(names)
    assert all(re.search(r"^    logging: \*container-logs$", block, re.M) for block in blocks)
    assert "x-logging: &container-logs\n  driver: json-file\n" in compose



def service(compose, name):
    services = re.split(r"^\S", compose.split("\nservices:\n", 1)[1], maxsplit=1, flags=re.M)[0]
    return re.search(rf"^  {name}:\n((?:    .*\n|\s*\n)*)", services, re.M).group(1)


def test_the_restore_server_is_internal_and_bounded():
    compose = (ROOT / "deploy/compose.yaml").read_text()
    overlay = (ROOT / "deploy/compose.restore-db.yaml").read_text()
    server = service(overlay, "restore-db")
    assert "\nnetworks:\n  restore:\n    internal: true\n" in compose
    assert re.search(r"^    networks:\n      - restore\n", server, re.M)
    assert "ports:" not in server and "postgres-data" not in server
    assert re.search(r"^    mem_limit: \S+", server, re.M)
    assert re.search(r"^    logging:\n      driver: json-file\n", server, re.M)
    image = re.compile(r"^    image: (postgres:\S+)$", re.M)
    assert image.search(server).group(1) == image.search(service(compose, "postgres")).group(1)
    # The live services always name the restore server, so a check never falls back to the
    # live one; its data directory is mounted only with the server itself.
    for name in ("web", "worker"):
        assert re.search(r"^    networks: (\*app-networks|&app-networks\n      - default\n"
                         r"      - restore)", service(compose, name), re.M)
        assert "restore-check" not in service(compose, name)
        assert "IIRP_RESTORE_SERVER_DIR" in service(overlay, name) or "*restore-env" in service(
            overlay, name)
    assert ("IIRP_RESTORE_DATABASE_URL: postgresql+psycopg://iirp:${IIRP_DB_PASSWORD}"
            "@restore-db:5432/") in compose
    assert "restore-check}:/app/restore-db:ro\n" in overlay
    limits = (ROOT / "deploy/compose.restore-limit.yaml").read_text()
    assert all(key in limits for key in ("restore-db:", "device_read_bps:", "device_write_bps:"))


def test_the_worker_has_a_memory_limit_and_no_swap():
    worker = service((ROOT / "deploy/compose.yaml").read_text(), "worker")
    memory = re.search(r"^    mem_limit: (\S+)$", worker, re.M)
    swap = re.search(r"^    memswap_limit: (\S+)$", worker, re.M)
    # memswap_limit is memory plus swap: equal to mem_limit, the worker cannot swap.
    assert memory and swap and memory.group(1) == swap.group(1)


def test_only_the_worker_is_given_the_tiingo_token():
    """The page is told whether a token is set (an empty value without one), not the token."""
    compose = (ROOT / "deploy/compose.yaml").read_text()
    web, worker = service(compose, "web"), service(compose, "worker")
    assert "IIRP_TIINGO_ENABLED: ${IIRP_TIINGO_API_KEY:+true}\n" in web
    assert not re.search(r"^\s+IIRP_TIINGO_API_KEY:", web + compose.split("\nservices:\n", 1)[0],
                         re.M)
    assert "IIRP_TIINGO_API_KEY: ${IIRP_TIINGO_API_KEY:-}\n" in worker
    guest = (ROOT / "deploy/compose.guest.yaml").read_text()
    assert "TIINGO" not in guest

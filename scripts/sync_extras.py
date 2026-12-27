"""Install optional development dependencies after syncing the core environment.

Runtime images install these at build time. Hashes are required, dependency
resolution is disabled and shared distributions must exactly match the core lock.
"""
import subprocess
import sys
import tomllib

from iirp.config import ROOT
from iirp.extensions import provided


def validate_lock(requirement, core):
    import re

    for line in requirement.read_text().replace("\\\n", " ").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, rest = line.partition("==")
        version = rest.split()[0] if rest else ""
        if not separator or not re.search(r"--hash=sha256:[a-f0-9]{64}(?:\s|$)", rest):
            raise SystemExit("Optional dependencies require exact versions and hashes")
        if name in core and core[name] != version:
            raise SystemExit(f"Optional dependency conflicts with core lock: {name}")


def main():
    core = {item["name"]: item["version"] for item in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    for requirement in provided("REQUIREMENTS"):
        validate_lock(requirement, core)
        subprocess.run(["uv", "pip", "install", "--python", sys.executable, "--require-hashes", "--no-deps", "-r", str(requirement)], check=True)


if __name__ == "__main__":
    main()

"""Supplement locks cannot omit hashes or replace core distributions."""
import pytest

from scripts.sync_extras import validate_lock


def test_supplements_require_hashes_and_exact_shared_versions(tmp_path):
    lock = tmp_path / "extra.lock"
    for content in ("shared==1.0\n", "shared>=1.0 --hash=sha256:" + "a" * 64 + "\n"):
        lock.write_text(content)
        with pytest.raises(SystemExit, match="versions and hashes"):
            validate_lock(lock, {"shared": "1.0"})
    lock.write_text("shared==2.0 --hash=sha256:" + "a" * 64 + "\n")
    with pytest.raises(SystemExit, match="conflicts with core lock"):
        validate_lock(lock, {"shared": "1.0"})
    lock.write_text("shared==1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n")
    validate_lock(lock, {"shared": "1.0"})

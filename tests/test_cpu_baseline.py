"""The locked wheels must run on an x86-64 server without the x86-64-v2 instructions."""

import tomllib
from pathlib import Path

LOCK = Path(__file__).resolve().parents[1] / "uv.lock"
FIRST_NUMPY_NEEDING_X86_64_V2 = (2, 4)


def test_the_locked_numpy_runs_on_a_baseline_x86_64_cpu() -> None:
    packages = tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]
    versions = [package["version"] for package in packages if package["name"] == "numpy"]

    assert versions, "numpy is no longer locked: remove this test and the constraint"
    for version in versions:
        major, minor = (int(part) for part in version.split(".")[:2])
        assert (major, minor) < FIRST_NUMPY_NEEDING_X86_64_V2, version

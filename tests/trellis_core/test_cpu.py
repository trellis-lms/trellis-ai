"""The CPUs a container may use, read from made-up cgroup files."""

import os
import sys
from pathlib import Path

import pytest

from trellis_core.cpu import usable_cpus


@pytest.fixture(autouse=True)
def _a_host_of_32_cpus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "sched_getaffinity", lambda _: set(range(32)), raising=False)


@pytest.mark.parametrize(
    ("files", "cpus"),
    [
        ({"cpu.max": "400000 100000\n"}, 4),
        ({"cpu.max": "150000 100000\n"}, 1),
        ({"cpu.max": "50000 100000\n"}, 1),
        ({"cpu.max": "6400000 100000\n"}, 32),
        ({"cpu.max": "max 100000\n"}, 32),
        ({"cpu/cpu.cfs_quota_us": "200000\n", "cpu/cpu.cfs_period_us": "100000\n"}, 2),
        ({"cpu/cpu.cfs_quota_us": "-1\n", "cpu/cpu.cfs_period_us": "100000\n"}, 32),
        ({}, 32),
    ],
    ids=["limit", "part", "under one", "over the host", "no limit", "v1", "v1 no limit", "none"],
)
def test_the_quota_counts_and_else_the_affinity(
    tmp_path: Path, files: dict[str, str], cpus: int
) -> None:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="ascii")

    assert usable_cpus(tmp_path) == cpus

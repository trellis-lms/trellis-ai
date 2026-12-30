"""The CPUs a process may really use, and model runtimes held to that number.

A runtime left to itself starts one thread per core of the host. In a container with a CPU limit
those threads take turns on a few CPUs, and each inference becomes several times slower.
"""

import contextlib
import importlib
import os
import sys
from pathlib import Path
from typing import Final, Protocol, cast

_CGROUP_ROOT: Final = Path("/sys/fs/cgroup")
# cgroup v2 holds "<quota> <period>" in one file, v1 the two numbers in two.
_V2_LIMIT: Final = "cpu.max"
_V1_QUOTA: Final = Path("cpu") / "cpu.cfs_quota_us"
_V1_PERIOD: Final = Path("cpu") / "cpu.cfs_period_us"


class _Torch(Protocol):
    def set_num_threads(self, threads: int) -> None: ...

    def set_num_interop_threads(self, threads: int) -> None: ...


def usable_cpus(cgroup_root: Path = _CGROUP_ROOT) -> int:
    """The container's CPU limit, never above the CPUs the process may run on; at least 1.

    A limit that is not a whole number counts downwards: one thread too many is throttled."""
    if sys.platform == "linux":
        available = len(os.sched_getaffinity(0))
    else:
        available = os.cpu_count() or 1
    limit = _cgroup_limit(cgroup_root)
    return max(1, available if limit is None else min(available, limit))


def limit_torch_threads() -> None:
    """Holds PyTorch, which the caller has imported or is about to, to :func:`usable_cpus`."""
    torch = cast(_Torch, importlib.import_module("torch"))
    torch.set_num_threads(usable_cpus())
    # PyTorch takes this only once, before its first parallel work.
    with contextlib.suppress(RuntimeError):
        torch.set_num_interop_threads(1)


def _cgroup_limit(root: Path) -> int | None:
    """Whole CPUs of the quota; ``None`` without one."""
    for read in (_v2_limit, _v1_limit):
        # No such file (not Linux, another cgroup version), or "max" for no quota.
        with contextlib.suppress(OSError, ValueError, ZeroDivisionError):
            quota, period = read(root)
            if quota > 0:
                return quota // period
    return None


def _v2_limit(root: Path) -> tuple[int, int]:
    quota, period = (root / _V2_LIMIT).read_text(encoding="ascii").split()
    return int(quota), int(period)


def _v1_limit(root: Path) -> tuple[int, int]:
    return (
        int((root / _V1_QUOTA).read_text(encoding="ascii")),
        int((root / _V1_PERIOD).read_text(encoding="ascii")),
    )

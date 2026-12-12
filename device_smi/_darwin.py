"""Dependency-free macOS system metrics through Mach and sysctl.

One ``CPU.metrics()`` call on macOS used to spawn four processes: ``top -l 1``
twice, ``vm_stat`` and ``ps``. ``top`` alone costs ~170 ms, and the fast-metrics
sampler calls this every 200 ms for the whole run, so a long quantization spent
most of its wall clock in ``subprocess.run``.

The same numbers are available from ``host_statistics``,
``sysctlbyname`` and ``task_info`` in ~150 us total.

Utilization is reported as *tick counts*, not a percentage: the caller divides
two consecutive samples, which is the only way to get a meaningful reading
without sleeping between reads.
"""

from __future__ import annotations

import ctypes


_LIBC_PATH = "/usr/lib/libSystem.B.dylib"

#: ``host_statistics`` flavor for cumulative per-state CPU ticks.
_HOST_CPU_LOAD_INFO = 3

#: ``cpu_ticks`` order is user, system, idle, nice.
_CPU_STATE_MAX = 4

#: ``task_info`` flavor for ``mach_task_basic_info``.
_MACH_TASK_BASIC_INFO = 20


class _HostCpuLoadInfo(ctypes.Structure):
    _fields_ = [("cpu_ticks", ctypes.c_uint32 * _CPU_STATE_MAX)]


class _MachTaskBasicInfo(ctypes.Structure):
    _fields_ = [
        ("virtual_size", ctypes.c_uint64),
        ("resident_size", ctypes.c_uint64),
        ("resident_size_max", ctypes.c_uint64),
        ("user_time_sec", ctypes.c_int32),
        ("user_time_usec", ctypes.c_int32),
        ("system_time_sec", ctypes.c_int32),
        ("system_time_usec", ctypes.c_int32),
        ("policy", ctypes.c_int32),
        ("suspend_count", ctypes.c_int32),
    ]


_LIBC = None


def _libc():
    global _LIBC
    if _LIBC is None:
        libc = ctypes.CDLL(_LIBC_PATH, use_errno=True)
        libc.mach_host_self.restype = ctypes.c_uint32
        _LIBC = libc
    return _LIBC


def _sysctl(name: str, size: int) -> int:
    libc = _libc()
    value = (ctypes.c_uint64 if size == 8 else ctypes.c_uint32)(0)
    length = ctypes.c_size_t(size)
    rc = libc.sysctlbyname(
        name.encode(), ctypes.byref(value), ctypes.byref(length), None, 0
    )
    if rc != 0:
        raise OSError(ctypes.get_errno(), f"sysctlbyname({name}) failed")
    return int(value.value)


def cpu_ticks() -> tuple[int, int]:
    """Return ``(total, idle)`` cumulative CPU ticks."""

    libc = _libc()
    count = ctypes.c_uint32(_CPU_STATE_MAX)
    info = _HostCpuLoadInfo()
    rc = libc.host_statistics(
        libc.mach_host_self(),
        _HOST_CPU_LOAD_INFO,
        ctypes.byref(info),
        ctypes.byref(count),
    )
    if rc != 0:
        raise OSError(rc, "host_statistics(HOST_CPU_LOAD_INFO) failed")
    user, system, idle, nice = info.cpu_ticks
    return user + system + idle + nice, idle


def memory_used() -> int:
    """Return used system memory in bytes."""

    total = _sysctl("hw.memsize", 8)
    page = _sysctl("hw.pagesize", 4)
    free_pages = _sysctl("vm.page_free_count", 8)
    return max(0, total - free_pages * page)


def process_rss() -> int:
    """Return this process's resident set size in bytes."""

    libc = _libc()
    info = _MachTaskBasicInfo()
    count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
    task = ctypes.c_uint32.in_dll(libc, "mach_task_self_")
    rc = libc.task_info(
        task, _MACH_TASK_BASIC_INFO, ctypes.byref(info), ctypes.byref(count)
    )
    if rc != 0:
        raise OSError(rc, "task_info(MACH_TASK_BASIC_INFO) failed")
    return int(info.resident_size)

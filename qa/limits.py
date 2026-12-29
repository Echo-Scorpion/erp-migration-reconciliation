"""Restrict the short-lived benchmark worker only. No host settings are changed."""

import os
import sys
from pathlib import Path

BUDGET = 8 * 1024**3


def _windows(priority):
    import ctypes as ct
    from ctypes.wintypes import DWORD, HANDLE

    size = ct.c_size_t
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    me = HANDLE(-1)

    def checked(ok):
        if not ok:
            raise ct.WinError(ct.get_last_error())

    # One hardware thread on each of four physical cores in the current group.
    if priority == "background":
        checked(kernel.SetPriorityClass(me, 0x4000))  # BELOW_NORMAL_PRIORITY_CLASS
    actual = kernel.GetPriorityClass(me)
    available, system = size(), size()
    checked(kernel.GetProcessAffinityMask(me, ct.byref(available), ct.byref(system)))
    length = DWORD()
    kernel.GetLogicalProcessorInformationEx(0, None, ct.byref(length))
    buf = ct.create_string_buffer(length.value)
    checked(kernel.GetLogicalProcessorInformationEx(0, buf, ct.byref(length)))
    pos = 0
    cpus = []
    physical = 0
    while pos < length.value:
        block = DWORD.from_buffer(buf, pos + 4).value
        if block < 32 + ct.sizeof(size) or pos + block > length.value:
            raise ValueError("Unsupported CPU information layout")
        # SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX, RelationProcessorCore,
        # first GROUP_AFFINITY starts 32 bytes into each record.
        affinity = size.from_buffer(buf, pos + 32).value & available.value
        group = ct.c_ushort.from_buffer(buf, pos + 32 + ct.sizeof(size)).value
        physical += 1
        if affinity and group == 0:
            cpus.append(affinity & -affinity)
        pos += block
    if not cpus:
        raise ValueError("No available cores in processor group zero")
    mask = sum(cpus[:4])
    checked(kernel.SetProcessAffinityMask(me, size(mask)))
    checked(kernel.GetProcessAffinityMask(me, ct.byref(available), ct.byref(system)))
    if available.value != mask:
        raise RuntimeError("Affinity did not apply")

    class Basic(ct.Structure):
        _fields_ = [
            ("time", ct.c_longlong * 2),
            ("flags", DWORD),
            ("low", size),
            ("high", size),
            ("processes", DWORD),
            ("affinity", size),
            ("priority", DWORD),
            ("scheduling", DWORD),
        ]

    class Limit(ct.Structure):
        _fields_ = [
            ("basic", Basic),
            ("counters", ct.c_ulonglong * 6),
            ("process", size),
            ("job", size),
            ("peakprocess", size),
            ("peakjob", size),
        ]

    class Memory(ct.Structure):
        _fields_ = [
            ("cb", DWORD),
            ("faults", DWORD),
            ("peak", size),
            ("working_set", size),
            ("pools", size * 4),
            ("private", size),
            ("peak_private", size),
        ]

    limit = Limit()
    limit.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limit.process = BUDGET
    kernel.CreateJobObjectW.restype = HANDLE
    job = HANDLE(kernel.CreateJobObjectW(None, None))
    checked(job)
    checked(kernel.SetInformationJobObject(job, 9, ct.byref(limit), ct.sizeof(limit)))
    checked(kernel.AssignProcessToJobObject(job, me))
    check = Limit()
    checked(kernel.QueryInformationJobObject(job, 9, ct.byref(check), ct.sizeof(check), None))
    if check.process != BUDGET or not check.basic.flags & 0x100:
        raise RuntimeError("Benchmark worker memory limit did not apply")

    def peak():
        usage = Memory()
        usage.cb = ct.sizeof(usage)
        checked(kernel.K32GetProcessMemoryInfo(me, ct.byref(usage), usage.cb))
        return {"peak_rss_bytes": usage.peak, "peak_private_bytes": usage.peak_private}

    # Host RAM and the private process ceiling are separate observations.
    class MemoryStatus(ct.Structure):
        _fields_ = [
            ("length", DWORD),
            ("load", DWORD),
            ("total", ct.c_ulonglong),
            ("available", ct.c_ulonglong),
            ("rest", ct.c_ulonglong * 5),
        ]

    memory = MemoryStatus()
    memory.length = ct.sizeof(memory)
    checked(kernel.GlobalMemoryStatusEx(ct.byref(memory)))
    installed = ct.c_ulonglong()
    installed_ok = kernel.GetPhysicallyInstalledSystemMemory(ct.byref(installed))
    return {
        "cpu_threads": mask.bit_count(),
        "host_physical_cores": physical,
        "host_installed_bytes": installed.value * 1024 if installed_ok else None,
        "host_usable_bytes": memory.total,
        "host_available_bytes": memory.available,
        "priority": {0x4000: "below_normal", 0x20: "normal"}.get(actual, str(actual)),
        "process_limit_bytes": check.process,
        "limit_type": "private_commit",
    }, peak


def _linux_topology():
    roots = Path("/sys/devices/system/cpu")
    try:
        return {
            int(cpu.name[3:]): tuple(
                (cpu / "topology" / name).read_text().strip()
                for name in ("physical_package_id", "core_id")
            )
            for cpu in roots.glob("cpu[0-9]*")
            if cpu.name[3:].isdecimal()
        }
    except OSError:
        return {}


def restrict(priority="background"):
    if sys.platform == "win32":
        return _windows(priority)
    import resource

    if not hasattr(os, "sched_setaffinity"):
        raise RuntimeError("Scale worker requires Windows or Linux")
    nice = os.nice(5 if priority == "background" else 0)
    topology = _linux_topology()
    cores = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        cores.setdefault(topology.get(cpu, cpu), cpu)
    os.sched_setaffinity(0, list(cores.values())[:4])
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limit = min(i for i in (soft, hard, BUDGET) if i != resource.RLIM_INFINITY)
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))

    def peak():
        return {"peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}

    return {
        "cpu_threads": len(os.sched_getaffinity(0)),
        "host_physical_cores": len(set(topology.values())) or None,
        "host_usable_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
        "host_available_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES"),
        "priority": f"nice {nice}",
        "process_limit_bytes": limit,
        "limit_type": "virtual_address_space",
    }, peak

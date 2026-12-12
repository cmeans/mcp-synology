"""System utilization tool: get_resource_usage."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_key_value,
    format_size,
    synology_error_response,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


def _format_rate(bytes_per_sec: float) -> str:
    """Format a transfer rate as human-readable string."""
    return f"{format_size(int(bytes_per_sec))}/s"


def _format_cpu(cpu: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract CPU utilization pairs."""
    pairs: list[tuple[str, str]] = []
    total = cpu.get("system_load", 0) + cpu.get("user_load", 0)
    # Some DSM versions provide 15min_load, 5min_load, 1min_load
    # Others provide system_load + user_load + other_load
    if "15min_load" in cpu:
        pairs.append(
            (
                "CPU load avg",
                f"1m={_load_avg(cpu, '1min_load')}  "
                f"5m={_load_avg(cpu, '5min_load')}  "
                f"15m={_load_avg(cpu, '15min_load')}",
            )
        )
    if total > 0:
        pairs.append(
            (
                "CPU usage",
                f"{total}% (system={cpu.get('system_load', 0)}%, user={cpu.get('user_load', 0)}%)",
            )
        )
    elif "other_load" in cpu:
        other = cpu.get("other_load", 0)
        pairs.append(("CPU usage", f"{other}%"))
    return pairs


def _mib(kib: int) -> str:
    return f"{kib // 1024:,} MiB"


def _format_memory(mem: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract memory utilization pairs.

    Synology doesn't document these fields. Read from a real NAS (DSM 7.1.1, #893), in KiB:
    ``total_real`` is the memory Linux can use and ``memory_size`` what's installed;
    ``avail_real`` behaves as free memory (Linux's MemFree, inferred from the arithmetic), not
    what Linux calls available (MemAvailable, which adds reclaimable cache); ``real_usage`` is
    ``total_real - avail_real - buffer - cached`` as a percentage of ``total_real``, so it
    leaves cache and buffers out; ``swap_usage`` is the percentage of ``total_swap`` used.
    Labeling ``avail_real`` "available" read as a NAS out of memory beside a low usage (#893).
    Cache is "mostly" reclaimable: Linux counts shared memory (tmpfs) in it, which isn't.
    """
    pairs: list[tuple[str, str]] = []
    usage_pct = mem.get("real_usage", 0)
    installed = mem.get("memory_size", 0)
    usable = mem.get("total_real", 0)
    free = mem.get("avail_real")
    cached = mem.get("cached")
    buffer = mem.get("buffer")
    swap_in = mem.get("si_disk", 0)

    if usage_pct:
        pairs.append(("Memory usage", f"{usage_pct}% (cache and buffers not counted)"))
    parts: list[str] = []
    if usable:
        size = f"{_mib(usable)} usable"
        if installed and installed != usable:
            size += f" ({_mib(installed)} installed)"
        parts.append(size)
        if free is not None and cached is not None and buffer is not None:
            used = usable - free - cached - buffer
            if used >= 0:  # parts that don't add up give no used figure, not a false 0
                parts.append(f"{_mib(used)} used")
    elif installed:
        parts.append(f"{_mib(installed)} installed")
    if parts and free is not None:
        parts.append(f"{_mib(free)} free")
    if parts and (cached or buffer):
        parts.append(
            f"{_mib((cached or 0) + (buffer or 0))} cache and buffers (mostly reclaimable)"
        )
    if parts:
        pairs.append(("Memory detail", ", ".join(parts)))
    swap_pct = mem.get("swap_usage")
    swap_total = mem.get("total_swap", 0)
    if swap_total and swap_pct is not None:
        pairs.append(("Swap", f"{swap_pct}% of {_mib(swap_total)} used"))
    if swap_in:
        pairs.append(("Swap in", f"{swap_in} pages/s"))
    return pairs


def _format_network(net: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Extract network utilization pairs."""
    pairs: list[tuple[str, str]] = []
    for iface in net:
        device = iface.get("device", "unknown")
        rx = iface.get("rx", 0)  # bytes/sec
        tx = iface.get("tx", 0)  # bytes/sec
        if rx or tx:
            pairs.append((f"Network ({device})", f"↓ {_format_rate(rx)}  ↑ {_format_rate(tx)}"))
    return pairs


def _format_disk(disks: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Extract disk I/O utilization pairs."""
    pairs: list[tuple[str, str]] = []
    for disk in disks:
        device = disk.get("device", "unknown")
        util = disk.get("utilization", 0)
        read_rate = disk.get("read_byte", 0)
        write_rate = disk.get("write_byte", 0)
        if util or read_rate or write_rate:
            detail = f"{util}% busy"
            if read_rate or write_rate:
                detail += f"  R={_format_rate(read_rate)}  W={_format_rate(write_rate)}"
            pairs.append((f"Disk ({device})", detail))
    return pairs


def _load_avg(cpu: dict[str, Any], key: str) -> str:
    """DSM reports load averages x100 (an idle 2-core VM gives ``1min_load=124``)."""
    return f"{float(cpu.get(key, 0)) / 100:.2f}"


async def get_resource_usage(client: DsmClient) -> str:
    """Get live system resource utilization."""
    if "SYNO.Core.System.Utilization" not in client._api_cache:
        error_response(
            ErrorCode.API_NOT_FOUND,
            "Resource usage failed: SYNO.Core.System.Utilization API not available.",
            retryable=False,
            suggestion="This API may require admin privileges or may not be available "
            "on this DSM version.",
        )

    try:
        data = await client.request("SYNO.Core.System.Utilization", "get")
    except SynologyError as e:
        if e.code == 105:
            error_response(
                ErrorCode.PERMISSION_DENIED,
                "Resource usage failed: Permission denied — admin account required.",
                retryable=False,
                suggestion="The SYNO.Core.System.Utilization API requires an admin DSM account. "
                "Configure an admin connection or check DSM user permissions.",
            )
        synology_error_response("Resource usage", e)

    pairs: list[tuple[str, str]] = []

    # CPU
    cpu = data.get("cpu", {})
    if cpu:
        pairs.extend(_format_cpu(cpu))

    # Memory
    mem = data.get("memory", {})
    if mem:
        pairs.extend(_format_memory(mem))

    # Network
    net = data.get("network", [])
    if net:
        pairs.extend(_format_network(net))

    # Disk
    disks = data.get("disk", {})
    if isinstance(disks, dict):
        disk_list = disks.get("disk", [])
    elif isinstance(disks, list):
        disk_list = disks
    else:
        disk_list = []
    if disk_list:
        pairs.extend(_format_disk(disk_list))

    if not pairs:
        # retryable=True matches the other ``unavailable`` call sites in
        # modules/system/info.py and the PR's error-code table. The API
        # responded successfully but populated nothing, which is more
        # likely transient (service warming up, monitor not ready after
        # reboot) than a permanent condition.
        error_response(
            ErrorCode.UNAVAILABLE,
            "Resource usage failed: No utilization data returned.",
            retryable=True,
            suggestion="The API returned successfully but no metrics were populated.",
        )

    return format_key_value(pairs, title="Resource Usage")

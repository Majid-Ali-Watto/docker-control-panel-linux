"""
Docker Engine API over the local socket: a faster source for data that is read every few seconds
(`docker stats` takes two seconds per sample, the API a few milliseconds).

Only a shortcut: a function here returns what the CLI command would print, or None when the API
cannot be used (Podman, a socket only root may open, a remote context); the command runs then.
"""

import http.client
import json
import os
import socket
import time

from src.config.config_manager import get_sudo_password
from src.docker.commands import DOCKER_CONTEXT_HOST
from src.utils.utils import CmdOutput, engine, run_cmd

_DEFAULT_SOCKET = "/var/run/docker.sock"
_SAMPLE_GAP = 0.5       # CPU % is the difference of two samples; closer ones are too coarse
_SAMPLE_MAX_AGE = 15    # seconds; an older one would show an average instead of the current load
_samples = {}           # container id -> (time, container CPU, system CPU) of the last refresh


class _Connection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=10)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _socket_path():
    """Socket of the engine the CLI commands talk to right now (the context can change any time)."""
    password = get_sudo_password()
    if engine() != "docker" or (password and not os.access(_DEFAULT_SOCKET, os.W_OK)):
        return None
    host = run_cmd(DOCKER_CONTEXT_HOST, sudo=True, sudo_password=password)
    return host[len("unix://"):] if host.startswith("unix://") else None


def _get(connection, url):
    """Decoded answer, or None when the container is gone."""
    connection.request("GET", url)
    response = connection.getresponse()
    body = response.read()
    if response.status == 404:
        return None
    if response.status != 200:
        raise OSError(f"{url}: HTTP {response.status}")
    return json.loads(body)


def _read_stats(connection, ids):
    answers = ((cid, _get(connection, f"/containers/{cid}/stats?stream=false&one-shot=true")) for cid in ids)
    return {cid: stats for cid, stats in answers if stats}


def _cpu_samples(stats):
    now = time.monotonic()
    return {cid: (now, s["cpu_stats"]["cpu_usage"]["total_usage"], s["cpu_stats"].get("system_cpu_usage", 0))
            for cid, s in stats.items()}


def container_stats():
    """The output of DOCKER_STATS_NO_STREAM, or None."""
    global _samples
    path = _socket_path()
    if not path:
        return None
    connection = _Connection(path)
    try:
        ids = [c["Id"] for c in _get(connection, "/containers/json")]
        now = time.monotonic()
        before = {cid: s for cid, s in _samples.items() if _SAMPLE_GAP <= now - s[0] < _SAMPLE_MAX_AGE}
        if not before.keys() >= set(ids):
            before = _cpu_samples(_read_stats(connection, ids))
            time.sleep(_SAMPLE_GAP)
        stats = _read_stats(connection, ids)
        _samples = after = _cpu_samples(stats)
        lines = [_format(cid, s, before.get(cid, after[cid]), after[cid]) for cid, s in stats.items()]
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None     # the command reports what is wrong
    finally:
        connection.close()
    output = CmdOutput("\n".join(lines))
    output.returncode = 0
    return output


def _size(value, base, units, digits):
    """A byte count as docker's CLI prints it: 12.5MiB (base 1024) or 1.2kB (base 1000)."""
    index = 0
    while value >= base and index < len(units) - 1:
        value, index = value / base, index + 1
    return f"{value:.{digits}g}{units[index]}"


def _binary(value):
    return _size(value, 1024, ("B", "KiB", "MiB", "GiB", "TiB"), 4)


def _decimal(value):
    return _size(value, 1000, ("B", "kB", "MB", "GB", "TB"), 3)


def _format(cid, stats, before, after):
    """One line of `docker stats`, calculated the way the CLI does it."""
    cpu, system = after[1] - before[1], after[2] - before[2]
    cpus = stats["cpu_stats"].get("online_cpus") or 1
    cpu_percent = cpu / system * cpus * 100 if cpu > 0 and system > 0 else 0

    memory = stats.get("memory_stats") or {}
    details, used, limit = memory.get("stats") or {}, memory.get("usage", 0), memory.get("limit", 0)
    cache = details.get("total_inactive_file", details.get("inactive_file", 0))      # cgroup v1, v2
    used -= cache if cache < used else 0

    networks = (stats.get("networks") or {}).values()
    blocks = (stats.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    read, written = (sum(b["value"] for b in blocks if b["op"].lower() == op) for op in ("read", "write"))
    return "\t".join((
        cid[:12], stats["name"].lstrip("/"), f"{cpu_percent:.2f}%",
        f"{_binary(used)} / {_binary(limit)}", f"{used / limit * 100 if limit else 0:.2f}%",
        f"{_decimal(sum(n['rx_bytes'] for n in networks))} / {_decimal(sum(n['tx_bytes'] for n in networks))}",
        f"{_decimal(read)} / {_decimal(written)}", str((stats.get("pids_stats") or {}).get("current", 0)),
    ))

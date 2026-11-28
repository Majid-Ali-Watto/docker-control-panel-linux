"""
Container health monitor: every minute it lists the containers' states and reports the ones that
need a look (unhealthy, restarting, dead, exited with an error code) — a badge on the sidebar's
Containers button, and a desktop notice when a container newly turns bad.
"""

import re

from src.config.config_manager import get_sudo_password
from src.docker.commands import DOCKER_PS_STATUS
from src.shared.helpers import is_error_output
from src.ui.cell_format import status_tone
from src.utils.threads import startThreadForTask
from src.utils.utils import run_cmd

CHECK_EVERY_MS = 60_000


# Exit codes of a container that was stopped rather than failed: SIGINT, SIGKILL (docker stop's
# timeout, compose down) and SIGTERM. A crash shows another code (1, 2, 3 …).
_STOPPED_BY_SIGNAL = {"130", "137", "143"}
_EXIT_CODE = re.compile(r"exited \((\d+)\)", re.IGNORECASE)


def is_problem(status):
    """True for a STATUS that needs attention: unhealthy, restarting, dead, or exited with an error
    code. Paused containers and containers stopped by a signal are not problems."""
    tone = status_tone(status)
    if tone == "bad":
        return True
    exited = _EXIT_CODE.search(str(status))
    return tone == "warn" and bool(exited) and exited.group(1) not in _STOPPED_BY_SIGNAL


def problem_containers(output):
    """{name: status} of the problem containers in `docker ps -a --format '{{.Names}}\\t{{.Status}}'`."""
    problems = {}
    for line in str(output).splitlines():
        name, _, status = line.partition("\t")
        if name.strip() and is_problem(status):
            problems[name.strip()] = status.strip()
    return problems


class HealthMonitor:
    """Polls container states off the Tk thread; `on_change(problems, newly_bad)` runs on the Tk
    thread whenever the set of problem containers changes. While docker cannot be reached nothing
    is reported (the badge keeps its last value until the next successful check)."""

    def __init__(self, root, on_change, interval_ms=CHECK_EVERY_MS):
        self.root = root
        self.on_change = on_change
        self.interval_ms = interval_ms
        self.problems = {}
        self._running = False
        self._reported = False   # the first report never notifies: those problems are not new

    def start(self):
        if not self._running:
            self._running = True
            self._tick()

    def stop(self):
        self._running = False

    def _tick(self):
        if not self._running:
            return
        startThreadForTask(self._check)
        self.root.after(self.interval_ms, self._tick)

    def _check(self):
        result = run_cmd(DOCKER_PS_STATUS, sudo=True, sudo_password=get_sudo_password())
        if is_error_output(result):
            return
        current = problem_containers(result)
        try:
            self.root.after(0, lambda: self._report(current))
        except RuntimeError:   # window closed meanwhile
            pass

    def _report(self, current):
        newly_bad = sorted(set(current) - set(self.problems)) if self._reported else []
        changed = current != self.problems or not self._reported
        self.problems, self._reported = current, True
        if changed:
            self.on_change(current, newly_bad)

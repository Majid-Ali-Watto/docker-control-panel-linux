"""
Scheduled cleanup (Settings → Automatic cleanup): while the app is open it removes dangling images
and the unused build cache every N days. The last run is remembered in the config file, so it
also catches up at start-up when it is overdue.
"""

import time

from src.config.config_manager import get_setting, set_setting, get_sudo_password
from src.docker.commands import DOCKER_IMAGE_PRUNE, DOCKER_BUILDER_PRUNE
from src.shared.helpers import is_error_output
from src.utils.threads import startThreadForTask
from src.utils.utils import run_cmd, is_docker_running

CLEANUP_CHOICES = {"Off": 0, "Every day": 1, "Every 7 days": 7, "Every 30 days": 30}
_FIRST_CHECK_MS = 30_000        # after start-up, once the window is settled
_CHECK_EVERY_MS = 3_600_000     # then hourly


def cleanup_due(now, last_run, every_days):
    """True when a cleanup every `every_days` days (0: off) last run at `last_run` is due."""
    return every_days > 0 and now - last_run >= every_days * 86400


def run_cleanup():
    """Prune dangling images, then the build cache; (success, combined output)."""
    outputs, ok = [], True
    for command in (DOCKER_IMAGE_PRUNE, DOCKER_BUILDER_PRUNE):
        result = run_cmd(command, sudo=True, sudo_password=get_sudo_password())
        ok = ok and not is_error_output(result)
        outputs.append(f"$ {command}\n{result}")
    return ok, "\n\n".join(outputs)


def schedule_cleanup(root, on_done):
    """Check now and then hourly; `on_done(success, output)` runs on the Tk thread after a cleanup."""
    def check():
        if cleanup_due(time.time(), get_setting("last_cleanup"), get_setting("auto_cleanup_days")):
            startThreadForTask(task)
        root.after(_CHECK_EVERY_MS, check)

    def task():
        if not is_docker_running():
            return
        ok, output = run_cleanup()
        if ok:
            set_setting("last_cleanup", time.time())
        try:
            root.after(0, lambda: on_done(ok, output))
        except RuntimeError:
            pass

    root.after(_FIRST_CHECK_MS, check)

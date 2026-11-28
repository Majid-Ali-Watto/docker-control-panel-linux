"""
Bulk container actions (start/stop/restart/delete all, prune stopped).
"""

from src.docker.actions import bulk_output, check_docker_running, confirm_and_run
from src.utils.utils import async_run
from src.docker.operations import run_docker_cmd
from src.config.config_manager import get_sudo_password
from src.docker.commands import (
    DOCKER_START_ALL, DOCKER_STOP_ALL, DOCKER_RESTART_ALL, DOCKER_RM_ALL, DOCKER_CONTAINER_PRUNE,
)


def start_all_containers(show_text_output_callback, show_loading_callback=None):
    if not check_docker_running(): return
    run_docker_cmd(DOCKER_START_ALL, sudo=True, sudo_password=get_sudo_password(),
                   callback=bulk_output(show_text_output_callback, "No containers to start."),
                   loading_callback=show_loading_callback)


def stop_all_containers(show_text_output_callback, show_loading_callback=None):
    if not check_docker_running(): return
    run_docker_cmd(DOCKER_STOP_ALL, sudo=True, sudo_password=get_sudo_password(),
                   callback=bulk_output(show_text_output_callback, "No containers to stop."),
                   loading_callback=show_loading_callback)


def restart_all_containers(show_text_output_callback, show_loading_callback=None):
    if not check_docker_running(): return
    run_docker_cmd(DOCKER_RESTART_ALL, sudo=True, sudo_password=get_sudo_password(),
                   callback=bulk_output(show_text_output_callback, "No running containers to restart."),
                   loading_callback=show_loading_callback)


def delete_all_containers(show_text_output_callback, parent=None, show_loading_callback=None):
    if not check_docker_running(): return
    confirm_and_run("Delete ALL containers?", DOCKER_RM_ALL,
                   show_text_output_callback, sudo=True, parent=parent,
                   show_loading_callback=show_loading_callback, nothing_text="No containers to delete.")


def prune_command(hours):
    """`docker container prune` for stopped containers older than `hours` (0: every stopped one)."""
    return DOCKER_CONTAINER_PRUNE.format(filters=f" --filter until={int(hours)}h" if hours else "")


def prune_containers(show_text_output_callback, parent=None, show_loading_callback=None):
    """Remove stopped containers, optionally only those older than a chosen age."""
    if not check_docker_running(): return
    from src.containers.dialogs import ask_prune_age
    hours = ask_prune_age(parent)
    if hours is None:
        return
    async_run(prune_command(hours), show_text_output_callback, sudo=True,
              sudo_password=get_sudo_password(), loading_callback=show_loading_callback, cancellable=False)

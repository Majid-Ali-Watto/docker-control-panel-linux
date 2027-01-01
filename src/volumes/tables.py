"""
Volume table views.
"""

import json

from src.docker.actions import check_docker_running
from src.config.config_manager import get_sudo_password
from src.utils.utils import async_run, run_cmd
from src.docker.commands import (
    DOCKER_DISK_USAGE_VERBOSE,
    DOCKER_PS_NAMES_ALL,
    DOCKER_INSPECT_MOUNTS,
    DOCKER_VOLUME_LS_IDS,
)

SIZE_PENDING = "…"


def _volume_containers():
    """{volume name: [container names]}, read with one `docker inspect` for all containers."""
    volume_containers = {}

    sudo_pw = get_sudo_password()
    names = run_cmd(DOCKER_PS_NAMES_ALL, sudo=True, sudo_password=sudo_pw)
    if getattr(names, "returncode", 0):     # every volume would look unused
        raise RuntimeError(names)
    if names.strip():
        inspected = run_cmd(DOCKER_INSPECT_MOUNTS.format(container_name=' '.join(names.split())),
                            sudo=True, sudo_password=sudo_pw)
        for line in inspected.splitlines():
            container_name, _, mounts = line.partition('\t')
            try:
                mount_list = json.loads(mounts)
            except ValueError:      # a container removed meanwhile: an error line
                continue
            for mount in mount_list or []:
                if mount.get('Type') == 'volume' and mount.get('Name'):
                    volume_containers.setdefault(mount['Name'], []).append(container_name.lstrip('/'))
    return volume_containers


def _parse_sizes(result):
    """{volume name: size} from the volumes section of `docker system df -v`."""
    lines = str(result).splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith('VOLUME NAME')), len(lines))
    sizes = {}
    for line in lines[start + 1:]:
        parts = line.split()
        if len(parts) < 3:      # the blank line after the section
            break
        sizes[parts[0]] = parts[2]
    return sizes


def _show(show_table_callback, show_loading_callback, title, append=False, keep=lambda containers: True):
    if not check_docker_running(): return

    def listed(result):
        containers = _volume_containers()
        return [[name, str(len(containers.get(name, []))), SIZE_PENDING, ', '.join(containers.get(name, [])) or '(unused)']
                for name in result.split() if keep(containers.get(name))]

    def show(rows):
        show_table_callback(["VOLUME NAME", "LINKS", "SIZE", "USED BY"], rows, 'volume', title, append)

    def show_names(rows):
        show(rows)
        if rows:
            # measuring takes docker seconds: no overlay, the list is usable meanwhile
            async_run(DOCKER_DISK_USAGE_VERBOSE,
                      lambda sizes: show([[r[0], r[1], sizes.get(r[0], ''), r[3]] for r in rows]),
                      sudo=True, sudo_password=get_sudo_password(), prepare=_parse_sizes)

    async_run(DOCKER_VOLUME_LS_IDS, show_names, sudo=True, sudo_password=get_sudo_password(),
              loading_callback=show_loading_callback, prepare=listed, report_errors=True)


def show_volumes(show_table_callback, show_loading_callback):
    """Show volumes with container usage information"""
    _show(show_table_callback, show_loading_callback, "Volumes")


def show_used_volumes(show_table_callback, show_loading_callback, append=False):
    """Show used volumes only."""
    _show(show_table_callback, show_loading_callback, "Used Volumes", append, bool)


def show_unused_volumes(show_table_callback, show_loading_callback, append=False):
    """Show unused volumes only."""
    _show(show_table_callback, show_loading_callback, "Unused Volumes", append, lambda containers: not containers)

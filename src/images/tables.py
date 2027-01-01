"""
Image table views.
"""

import json
from concurrent.futures import ThreadPoolExecutor

from src.docker.operations import show_table_command
from src.docker.actions import check_docker_running
from src.config.config_manager import get_sudo_password
from src.utils.utils import async_run, run_cmd
from src.docker.commands import (
    DOCKER_IMAGES_ALL,
    DOCKER_IMAGES_DANGLING,
    DOCKER_PS_IDS_ALL,
    DOCKER_INSPECT_IMAGE,
    DOCKER_IMAGE_INSPECT,
    DOCKER_IMAGETOOLS_MANIFEST,
)
from src.shared.helpers import _quote, is_error_output


def show_images(show_table_callback, show_loading_callback):
    """Show all images"""
    if not check_docker_running(): return
    show_table_command(
        DOCKER_IMAGES_ALL,
        ["REPOSITORY", "TAG", "IMAGE ID", "SIZE", "CREATED"],
        sudo=True, sudo_password=get_sudo_password(),
        table_callback=show_table_callback,
        loading_callback=show_loading_callback,
        table_type='image',
        table_title="Images"
    )


def show_dangling_images(show_table_callback, show_loading_callback):
    """Show untagged (dangling) images, the layers `Prune` would remove"""
    if not check_docker_running(): return
    show_table_command(
        DOCKER_IMAGES_DANGLING,
        ["REPOSITORY", "TAG", "IMAGE ID", "SIZE", "CREATED"],
        sudo=True, sudo_password=get_sudo_password(),
        table_callback=show_table_callback,
        loading_callback=show_loading_callback,
        table_type='image',
        table_title="Dangling Images"
    )


def _split_used_images(result):
    """(used rows, unused rows) of an image list, read with one `docker inspect` for all containers.
    Raises RuntimeError when the containers cannot be read: every image would look unused."""
    rows = [parts for parts in (line.split('\t') for line in result.splitlines() if line.strip()) if len(parts) >= 4]
    sudo_pw = get_sudo_password()
    container_ids = run_cmd(DOCKER_PS_IDS_ALL, sudo=True, sudo_password=sudo_pw)
    if getattr(container_ids, "returncode", 0):
        raise RuntimeError(container_ids)
    used = set()
    if container_ids.strip():
        # a container removed meanwhile only adds an error line; the other IDs are still printed
        for image_id in run_cmd(DOCKER_INSPECT_IMAGE.format(container_id=' '.join(container_ids.split())),
                                sudo=True, sudo_password=sudo_pw).split():
            used.add(image_id.replace('sha256:', '')[:12])
    return [r for r in rows if r[2][:12] in used], [r for r in rows if r[2][:12] not in used]


def _show_images_by_use(show_table_callback, show_loading_callback, used, title, append):
    if not check_docker_running(): return
    async_run(
        DOCKER_IMAGES_ALL,
        lambda rows: show_table_callback(["REPOSITORY", "TAG", "IMAGE ID", "SIZE", "CREATED"], rows,
                                         'image', title, append),
        sudo=True, sudo_password=get_sudo_password(), loading_callback=show_loading_callback,
        prepare=lambda result: _split_used_images(result)[0 if used else 1], report_errors=True,
    )


def show_unused_images(show_table_callback, show_loading_callback, append=False):
    """Show unused images"""
    _show_images_by_use(show_table_callback, show_loading_callback, False, "Unused Images", append)


def show_used_images(show_table_callback, show_loading_callback, append=False):
    """Show used images"""
    _show_images_by_use(show_table_callback, show_loading_callback, True, "Used Images", append)


UPDATE_AVAILABLE = "update available"
UP_TO_DATE = "up to date"


def update_state(local_inspect, remote_manifest):
    """Compare an image with its registry: `local_inspect` is `docker image inspect` JSON (its
    RepoDigests record the digest each tag was pulled at), `remote_manifest` the output of
    `docker buildx imagetools inspect --format '{{json .Manifest}}'`."""
    try:
        local = json.loads(str(local_inspect))
        local = local[0] if isinstance(local, list) and local else {}
    except ValueError:
        local = {}
    digests = {str(d).rpartition("@")[2] for d in (local.get("RepoDigests") or [])}
    if not digests:
        return "built locally (no registry digest)"
    if is_error_output(remote_manifest):
        text = str(remote_manifest)
        if "buildx" in text and ("unknown" in text or "not a docker command" in text):
            return "cannot check: docker buildx is not installed"
        first = next((line for line in text.splitlines() if line.strip()), "no output")
        return f"cannot check: {first.strip()[:80]}"
    try:
        remote = json.loads(str(remote_manifest)).get("digest", "")
    except (ValueError, AttributeError):
        remote = ""
    if not remote:
        return "cannot check: no digest in the registry answer"
    return UP_TO_DATE if remote in digests else UPDATE_AVAILABLE


def _check_image(row):
    repo, tag, image_id, size, created = (row + [""] * 5)[:5]
    ref = _quote(f"{repo}:{tag}")
    sudo_pw = get_sudo_password()
    local = run_cmd(DOCKER_IMAGE_INSPECT.format(image=ref), sudo=True, sudo_password=sudo_pw)
    remote = run_cmd(DOCKER_IMAGETOOLS_MANIFEST.format(image=ref), sudo=True, sudo_password=sudo_pw)
    return [repo, tag, image_id, size, update_state(local, remote), created]


def check_image_updates(show_table_callback, show_loading_callback):
    """Images (with a tag) next to whether their registry has a newer build of that tag. Each check
    asks the registry for the tag's digest (on Docker Hub this counts toward its pull rate limit)."""
    if not check_docker_running(): return

    def check(result):   # minutes with many images: never on the Tk thread
        rows = [line.split("\t") for line in result.splitlines() if line.strip()]
        rows = [r for r in rows if len(r) >= 3 and "<none>" not in (r[0], r[1])]
        with ThreadPoolExecutor(max_workers=4) as pool:
            checked = list(pool.map(_check_image, rows))
        checked.sort(key=lambda r: r[4] != UPDATE_AVAILABLE)   # updates first, docker's order otherwise
        return checked

    async_run(DOCKER_IMAGES_ALL,
              lambda checked: show_table_callback(["REPOSITORY", "TAG", "IMAGE ID", "SIZE", "UPDATE", "CREATED"],
                                                  checked, 'image', "Image Updates", False),
              sudo=True, sudo_password=get_sudo_password(), loading_callback=show_loading_callback,
              prepare=check, report_errors=True)

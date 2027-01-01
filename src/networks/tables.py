"""
Network table views: networks, and the host ports containers publish.
"""

from src.docker.operations import show_table_command
from src.docker.actions import check_docker_running
from src.config.config_manager import get_sudo_password
from src.docker.commands import DOCKER_NETWORK_LS, DOCKER_PS_PORTS
from src.utils.utils import async_run


def show_networks(show_table_callback, show_loading_callback):
    """Show Docker networks"""
    if not check_docker_running(): return
    show_table_command(
        DOCKER_NETWORK_LS,
        ["NETWORK ID", "NAME", "DRIVER", "SCOPE", "CREATED"],
        sudo=True, sudo_password=get_sudo_password(),
        table_callback=show_table_callback,
        loading_callback=show_loading_callback,
        table_type='network',
        table_title="Docker Networks"
    )


PORT_COLUMNS = ["HOST PORT", "CONTAINER PORT", "PROTOCOL", "HOST IP", "CONTAINER", "CONTAINER ID"]


def parse_published_ports(container_id, name, ports_text):
    """Rows (see PORT_COLUMNS) for the published ports in a `docker ps` PORTS cell, e.g.
    "0.0.0.0:8080->80/tcp, [::]:8080->80/tcp, 5432/tcp". Unpublished ports are skipped and the
    IPv4 / IPv6 copies of one mapping are merged into one row."""
    merged = {}
    for part in str(ports_text).split(","):
        host, arrow, target = part.strip().partition("->")
        if not arrow:
            continue
        host_ip, _, host_port = host.rpartition(":")
        container_port, _, protocol = target.partition("/")
        key = (host_port, container_port, protocol or "tcp")
        ips = merged.setdefault(key, [])
        if host_ip and host_ip not in ips:
            ips.append(host_ip)
    return [[host_port, container_port, protocol, ", ".join(ips), name, container_id]
            for (host_port, container_port, protocol), ips in merged.items()]


def port_url(host_port, host_ips):
    """The http URL that reaches a published port from this machine."""
    port = str(host_port).split("-")[0]
    ips = [ip.strip() for ip in str(host_ips).split(",") if ip.strip()]
    specific = [ip for ip in ips if ip not in ("0.0.0.0", "::", "[::]")]
    host = specific[0] if specific and len(specific) == len(ips) else "localhost"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


def show_ports(show_table_callback, show_loading_callback):
    """Every host port published by a running container, and which container owns it."""
    if not check_docker_running(): return

    def callback(result):
        rows = []
        for line in result.splitlines():
            container_id, _, rest = line.partition("\t")
            name, _, ports = rest.partition("\t")
            rows += parse_published_ports(container_id, name, ports)
        rows.sort(key=lambda r: (r[2], int(r[0].split("-")[0]) if r[0].split("-")[0].isdigit() else 0))
        show_table_callback(PORT_COLUMNS, rows, 'port', "Published Ports", False)

    async_run(DOCKER_PS_PORTS, callback, sudo=True, sudo_password=get_sudo_password(),
              loading_callback=show_loading_callback, report_errors=True)

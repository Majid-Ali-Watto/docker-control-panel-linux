"""
Readable container details built from `docker inspect` JSON: state, health, restarts, ports,
networks, mounts and environment.
"""

import json
import re
import shlex

_NO_TIME = "0001-01-01T00:00:00Z"
_SECRET_WORDS = ("PASSWORD", "PASSWD", "PASSPHRASE", "SECRET", "TOKEN", "APIKEY", "CREDENTIAL")
# whole name parts (split on _ - .) that mark a secret: DB_PASS, AWS_ACCESS_KEY_ID, BASIC_AUTH …
_SECRET_PARTS = {"PASS", "PWD", "KEY", "AUTH", "CREDS"}
_NOT_SECRET = {"PWD", "OLDPWD"}   # the shell's working directories
_MASK = "••••••••"


def _is_secret(name):
    name = str(name).upper().lstrip("-")
    if name in _NOT_SECRET:
        return False
    return (any(word in name for word in _SECRET_WORDS)
            or any(part in _SECRET_PARTS for part in re.split(r"[_.\-]", name)))


def _masked_command(args):
    """The command line with secret-looking values hidden: --password=x, --token x, API_KEY=x."""
    shown, hide_next = [], False
    for arg in args:
        arg = str(arg)
        name, sep, value = arg.partition("=")
        if hide_next:
            shown.append(_MASK)
        elif sep and value and _is_secret(name):
            shown.append(f"{name}={_MASK}")
        else:
            shown.append(arg)
        hide_next = arg.startswith("-") and not sep and (_is_secret(arg) or "PASS" in arg.upper())   # --requirepass
    return " ".join(shown)


def _yes_no(value):
    return "yes" if value else "no"


def _when(value):
    return "—" if not value or value == _NO_TIME else str(value)


def _section(title, lines):
    return [""] + [title] + [f"  {line}" for line in lines] if lines else []


def _environment(config):
    """KEY=value lines; values of secret-looking variables are hidden (Inspect shows them raw)."""
    lines = []
    for entry in config.get("Env") or []:
        key, sep, value = str(entry).partition("=")
        hidden = sep and value and _is_secret(key)
        lines.append(f"{key}={_MASK}" if hidden else str(entry))
    return lines


def _ports(data):
    lines = []
    for container_port, bindings in sorted((data.get("NetworkSettings", {}).get("Ports") or {}).items()):
        if not bindings:
            lines.append(f"{container_port}  (not published)")
            continue
        for bind in bindings:
            host = bind.get("HostIp") or "0.0.0.0"
            lines.append(f"{container_port}  →  {host}:{bind.get('HostPort', '')}")
    return lines


def _networks(data):
    return [f"{name:<24}{info.get('IPAddress') or '—'}"
            for name, info in sorted((data.get("NetworkSettings", {}).get("Networks") or {}).items())]


def _mounts(data):
    lines = []
    for mount in data.get("Mounts") or []:
        source = mount.get("Name") or mount.get("Source") or "—"
        mode = "rw" if mount.get("RW", True) else "ro"
        lines.append(f"{mount.get('Type', ''):<7}{source}  →  {mount.get('Destination', '')}  ({mode})")
    return lines


def format_container_details(inspect_text):
    """Details of the container in `docker inspect` output as plain text. Anything that is not
    inspect JSON (an error message, say) is returned unchanged."""
    try:
        data = json.loads(inspect_text)
    except (TypeError, ValueError):
        return inspect_text
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return inspect_text
    data = data[0]

    state = data.get("State") or {}
    config = data.get("Config") or {}
    policy = (data.get("HostConfig") or {}).get("RestartPolicy") or {}
    health = state.get("Health") or {}

    status = state.get("Status", "unknown")
    if health.get("Status"):
        status += f" ({health['Status']})"
    restart_policy = policy.get("Name") or "no"
    if restart_policy == "on-failure" and policy.get("MaximumRetryCount"):
        restart_policy += f":{policy['MaximumRetryCount']}"
    command = _masked_command((config.get("Entrypoint") or []) + (config.get("Cmd") or [])) or "—"

    lines = [
        f"Container   {data.get('Name', '').lstrip('/')}  ({str(data.get('Id', ''))[:12]})",
        f"Image       {config.get('Image', '—')}",
        f"Command     {command}",
        f"Created     {_when(data.get('Created'))}",
    ]
    lines += _section("STATE", [
        f"Status        {status}",
        f"Exit code     {state.get('ExitCode', '—')}",
        f"OOM killed    {_yes_no(state.get('OOMKilled'))}",
        f"Restarts      {data.get('RestartCount', 0)}   (policy: {restart_policy})",
        f"Started       {_when(state.get('StartedAt'))}",
        f"Finished      {_when(state.get('FinishedAt'))}",
    ] + ([f"Error         {state['Error']}"] if state.get("Error") else []))

    if health:
        checks = health.get("Log") or []
        health_lines = [f"Status           {health.get('Status', '—')}",
                        f"Failing streak   {health.get('FailingStreak', 0)}"]
        if checks:
            last = checks[-1]
            health_lines.append(f"Last check       exit {last.get('ExitCode', '—')} at {_when(last.get('End'))}")
            output = str(last.get("Output", "")).strip()
            if output:
                health_lines.append(f"Output           {output.splitlines()[0][:200]}")
        lines += _section("HEALTH", health_lines)

    lines += _section("PORTS", _ports(data))
    lines += _section("NETWORKS", _networks(data))
    lines += _section("MOUNTS", _mounts(data))
    lines += _section("ENVIRONMENT  (secret-looking values hidden — use Inspect for the raw output)",
                      _environment(config))
    return "\n".join(lines)


def _first_object(text):
    try:
        data = json.loads(str(text or ""))
    except ValueError:
        return {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


_ANONYMOUS_VOLUME = re.compile(r"^[0-9a-f]{64}$")


def run_settings(container_json, image_json="", keep_anonymous_volumes=False):
    """The `docker run` settings of a container (from `docker inspect`) for the Run dialog, so it
    can be duplicated or recreated: name, restart policy, ports, environment, volumes, network,
    command and the common extra flags (limits, privileged, capabilities). Environment and command
    the image already sets (`image_json`: `docker image inspect`) are left out. Anonymous volumes
    are only kept when the new container replaces the old one; a copy would share their data."""
    container = _first_object(container_json)
    image_config = _first_object(image_json).get("Config") or {}
    config = container.get("Config") or {}
    host = container.get("HostConfig") or {}

    policy = host.get("RestartPolicy") or {}
    restart = policy.get("Name") or "no"
    if restart == "on-failure" and policy.get("MaximumRetryCount"):
        restart = f"on-failure:{policy['MaximumRetryCount']}"

    ports = []
    for container_port, bindings in sorted((host.get("PortBindings") or {}).items()):
        target = container_port[:-4] if container_port.endswith("/tcp") else container_port
        for binding in bindings or [{}]:
            host_ip, host_port = binding.get("HostIp") or "", binding.get("HostPort") or ""
            ports.append(":".join(part for part in (host_ip, host_port, target) if part))

    volumes = []
    for mount in container.get("Mounts") or []:
        kind, source = mount.get("Type"), mount.get("Source") if mount.get("Type") == "bind" else mount.get("Name")
        if kind not in ("bind", "volume") or not source or not mount.get("Destination"):
            continue
        if kind == "volume" and _ANONYMOUS_VOLUME.match(source) and not keep_anonymous_volumes:
            continue
        volumes.append(f"{source}:{mount['Destination']}" + ("" if mount.get("RW", True) else ":ro"))

    image_env = set(image_config.get("Env") or [])
    network = host.get("NetworkMode") or ""
    cmd = config.get("Cmd") or []
    extra = []
    if host.get("Memory"):
        extra += ["--memory", str(host["Memory"])]
    if host.get("NanoCpus"):
        extra += ["--cpus", f"{host['NanoCpus'] / 1e9:g}"]
    if host.get("Privileged"):
        extra.append("--privileged")
    for capability in host.get("CapAdd") or []:
        extra += ["--cap-add", str(capability)]

    return {
        "image": config.get("Image") or container.get("Image", ""),
        "name": str(container.get("Name", "")).lstrip("/"),
        "restart": restart,
        "ports": ports,
        "envs": [e for e in config.get("Env") or [] if e not in image_env],
        "volumes": volumes,
        "network": "" if network in ("default", "bridge") else network,
        "command": "" if cmd == (image_config.get("Cmd") or []) else shlex.join(str(c) for c in cmd),
        "extra": shlex.join(extra),
        "running": bool((container.get("State") or {}).get("Running")),
    }


def current_limits(container_json):
    """(restart policy, memory, cpus) of a container, as typed in the Limits dialog ('' = none)."""
    settings = run_settings(container_json)
    host = _first_object(container_json).get("HostConfig") or {}
    memory = host.get("Memory") or 0
    for unit, size in (("g", 1 << 30), ("m", 1 << 20), ("k", 1 << 10)):
        if memory and memory % size == 0:
            memory = f"{memory // size}{unit}"
            break
    cpus = host.get("NanoCpus") or 0
    return settings["restart"], str(memory or ""), f"{cpus / 1e9:g}" if cpus else ""

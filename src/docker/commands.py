"""
Docker Commands Constants
Centralized location for all Docker CLI commands used in the application.
"""

# Command templates for various Docker operations, categorized by functionality.

# System commands
DOCKER_DISK_STORAGE_SIMPLE = "docker system df"
DOCKER_DISK_USAGE_VERBOSE = "docker system df -v"
DOCKER_SYSTEM_PRUNE = "docker system prune -f"
DOCKER_INFO = "docker info"
DOCKER_VERSION = "docker version"
DOCKER_CLIENT_VERSION = "docker version --format '{{.Client.Version}}'"
DOCKER_INFO_SUMMARY = "docker info --format '{{.ServerVersion}}\t{{.Containers}}\t{{.ContainersRunning}}\t{{.Images}}\t{{.OperatingSystem}}'"
DOCKER_CONTEXT_SHOW = "docker context show"
DOCKER_CONTEXT_HOST = "docker context inspect --format '{{.Endpoints.docker.Host}}'"
DOCKER_BUILDX_LS = "docker buildx ls"
DOCKER_BUILDER_PRUNE = "docker builder prune -f"

# Context commands
DOCKER_CONTEXT_LS = "docker context ls --format '{{.Name}}\t{{.Description}}\t{{.DockerEndpoint}}\t{{.Current}}'"
DOCKER_CONTEXT_USE = "docker context use {context}"
DOCKER_CONTEXT_INSPECT = "docker context inspect {context}"

# Events commands
DOCKER_EVENTS = "docker events --since {since}{filters} --format '{{{{.Time}}}}\t{{{{.Type}}}}\t{{{{.Action}}}}\t{{{{.Actor.ID}}}}\t{{{{.Actor.Attributes.name}}}}'"

# Container list commands
DOCKER_PS_RUNNING = "docker ps --format '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_PS_ALL = "docker ps -a --format '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_PS_STOPPED = "docker ps -a --filter 'status=exited' --format '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_PS_PAUSED = "docker ps -a --filter 'status=paused' --format '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_PS_IDS_ALL = "docker ps -aq"
DOCKER_PS_IDS_RUNNING = "docker ps -q"
DOCKER_PS_IDS_BY_VOLUME = "docker ps -aq --filter volume={volume}"
DOCKER_PS_NAMES_ALL = "docker ps -a --format '{{.Names}}'"
DOCKER_PS_STATUS = "docker ps -a --format '{{.Names}}\t{{.Status}}'"
DOCKER_PS_PORTS = "docker ps --format '{{.ID}}\t{{.Names}}\t{{.Ports}}'"

# Container stats
DOCKER_STATS_NO_STREAM = "docker stats --no-stream --format '{{.ID}}\t{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.NetIO}}\t{{.BlockIO}}\t{{.PIDs}}' $(docker ps -q)"

# Container actions
DOCKER_START_ALL = "docker start $(docker ps -aq)"
DOCKER_STOP_ALL = "docker stop $(docker ps -aq)"
DOCKER_RESTART_ALL = "docker restart $(docker ps -q)"
DOCKER_RM_ALL = "docker rm -f $(docker ps -aq)"
DOCKER_STOP_ALL_SAFE = "docker stop $(docker ps -aq) 2>/dev/null || true"
DOCKER_RM_ALL_SAFE = "docker rm -f $(docker ps -aq) 2>/dev/null || true"
DOCKER_CONTAINER_START = "docker start {containers}"
DOCKER_CONTAINER_STOP = "docker stop {containers}"
DOCKER_CONTAINER_RESTART = "docker restart {containers}"
DOCKER_CONTAINER_RM = "docker rm -f {containers}"
DOCKER_CONTAINER_PAUSE = "docker pause {containers}"
DOCKER_CONTAINER_UNPAUSE = "docker unpause {containers}"
DOCKER_CONTAINER_RENAME = "docker rename {old_name} {new_name}"
DOCKER_CONTAINER_COMMIT = "docker commit {container} {image}"
DOCKER_CONTAINER_INSPECT = "docker inspect {container}"
DOCKER_CONTAINER_LOGS = "docker logs {timestamps_flag} --tail {lines} {container}"
DOCKER_CONTAINER_LOGS_FOLLOW = "docker logs {timestamps_flag} --tail {lines} --follow {container}"
DOCKER_CONTAINER_TOP = "docker top {container}"
DOCKER_CONTAINER_DIFF = "docker diff {container}"
DOCKER_CONTAINER_EXPORT = "docker export -o {output_file} {container}"
DOCKER_EXEC_LS = "docker exec {container} ls -la {path}"
DOCKER_CP_FROM = "docker cp {container}:{src} {dest}"
DOCKER_CP_TO = "docker cp {src} {container}:{dest}"
DOCKER_CONTAINER_UPDATE = "docker update{options} {container}"
DOCKER_CONTAINER_PRUNE = "docker container prune -f{filters}"
DOCKER_CONTAINER_REPLACE = ("docker stop {old} && docker rename {old} {backup} && "
                            "if {run}; then docker rm {backup}; else docker rm -f {old} >/dev/null 2>&1; docker rename {backup} {old}{restart}; false; fi")

# Image commands
DOCKER_IMAGES_ALL = "docker images --format '{{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_IMAGES_DANGLING = "docker images --filter dangling=true --format '{{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedAt}}'"
DOCKER_IMAGES_IDS_ALL = "docker images -aq"
DOCKER_RMI_ALL = "docker rmi -f $(docker images -aq)"
DOCKER_RMI_ALL_SAFE = "docker rmi -f $(docker images -aq) 2>/dev/null || true"
DOCKER_IMAGE_RM = "docker rmi -f {images}"
DOCKER_IMAGE_PRUNE = "docker image prune -f"
DOCKER_IMAGE_TAG = "docker tag {source} {target}"
DOCKER_IMAGE_SAVE = "docker save -o {output_file} {image}"
DOCKER_IMAGE_LOAD = "docker load -i {input_file}"
DOCKER_IMAGE_IMPORT = "docker import {input_file} {image}"
DOCKER_SCOUT_CVES = "docker scout cves {image}"
DOCKER_IMAGE_BUILD = "docker build {tag}{dockerfile}{build_args}{context}"
DOCKER_IMAGE_HISTORY = "docker history {image}"
DOCKER_IMAGE_INSPECT = "docker image inspect {image}"
DOCKER_IMAGETOOLS_MANIFEST = "docker buildx imagetools inspect --format '{{{{json .Manifest}}}}' {image}"

# Volume commands
DOCKER_VOLUME_LS_IDS = "docker volume ls -q"
DOCKER_VOLUME_LS_DANGLING = "docker volume ls -qf dangling=true"
DOCKER_VOLUME_PRUNE = "docker volume prune -a -f"
DOCKER_VOLUME_RM_ALL = "docker volume rm $(docker volume ls -q)"
DOCKER_VOLUME_RM_ALL_SAFE = "docker volume rm $(docker volume ls -q) 2>/dev/null || true"
DOCKER_VOLUME_CREATE = "docker volume create {name}"
DOCKER_VOLUME_RM = "docker volume rm {volumes}"
DOCKER_VOLUME_INSPECT = "docker volume inspect {volume}"
DOCKER_VOLUME_BACKUP = "docker run --rm -v {volume}:/volume:ro -v {backup_dir}:/backup alpine tar czf /backup/{archive} -C /volume ."
DOCKER_VOLUME_RESTORE = ("docker run --rm -v {volume}:/volume -v {archive}:/backup.tar.gz:ro alpine "
                         "sh -c 'tar tzf /backup.tar.gz >/dev/null && find /volume -mindepth 1 -delete && tar xzf /backup.tar.gz -C /volume'")

# Network commands
DOCKER_NETWORK_LS = "docker network ls --format '{{.ID}}\t{{.Name}}\t{{.Driver}}\t{{.Scope}}\t{{.CreatedAt}}'"
DOCKER_NETWORK_NAMES = "docker network ls --format '{{.Name}}'"
DOCKER_NETWORK_CREATE = "docker network create --driver {driver}{options} {name}"
DOCKER_NETWORK_RM = "docker network rm {networks}"
DOCKER_NETWORK_INSPECT = "docker network inspect {network}"
DOCKER_NETWORK_PRUNE = "docker network prune -f"
DOCKER_NETWORK_CONNECT = "docker network connect {network} {container}"
DOCKER_NETWORK_DISCONNECT = "docker network disconnect {network} {container}"

# Compose commands
DOCKER_COMPOSE_LS = "docker compose ls --format json"
DOCKER_COMPOSE_PS = "docker compose {files} ps --all --format json"
DOCKER_COMPOSE_UP = "docker compose {files} up -d"
DOCKER_COMPOSE_UP_BUILD = "docker compose {files} up -d --build"
DOCKER_COMPOSE_BUILD = "docker compose {files} build"
DOCKER_COMPOSE_PULL = "docker compose {files} pull"
DOCKER_COMPOSE_STOP = "docker compose {files} stop"
DOCKER_COMPOSE_DOWN = "docker compose {files} down"
DOCKER_COMPOSE_DOWN_VOLUMES = "docker compose {files} down -v"
DOCKER_COMPOSE_RESTART = "docker compose {files} restart"
DOCKER_COMPOSE_LOGS = "docker compose {files} logs --tail {lines}"
DOCKER_COMPOSE_LOGS_FOLLOW = "docker compose {files} logs --tail {lines} --follow"
DOCKER_COMPOSE_CONFIG = "docker compose {files} config"
DOCKER_COMPOSE_CONFIG_CHECK = "docker compose --project-directory {project_dir} {files} config --quiet"
DOCKER_COMPOSE_SERVICE_START = "docker compose {files} start {services}"
DOCKER_COMPOSE_SERVICE_STOP = "docker compose {files} stop {services}"
DOCKER_COMPOSE_SERVICE_RESTART = "docker compose {files} restart {services}"
DOCKER_COMPOSE_SERVICE_SCALE = "docker compose {files} up -d --no-recreate --scale {scale} {service}"
DOCKER_COMPOSE_SERVICE_LOGS = "docker compose {files} logs --tail {lines} {service}"
DOCKER_COMPOSE_SERVICE_LOGS_FOLLOW = "docker compose {files} logs --tail {lines} --follow {service}"

# Inspect commands
DOCKER_INSPECT_IMAGE = "docker inspect --format='{{{{.Image}}}}' {container_id}"
DOCKER_INSPECT_MOUNTS = "docker inspect --format='{{{{.Name}}}}\t{{{{json .Mounts}}}}' {container_name}"
DOCKER_INSPECT_ANCESTOR = "docker ps -a --filter ancestor={image_id} --format '{{{{.ID}}}}'"

# Registry commands
DOCKER_LOGIN = "docker login -u {username} --password-stdin{registry}"
DOCKER_LOGOUT = "docker logout{registry}"

# Pull / push commands
DOCKER_PULL = "docker pull {image_name}"
DOCKER_IMAGE_PUSH = "docker push {image}"
DOCKER_SEARCH = "docker search --format '{{{{.Name}}}}\t{{{{.Description}}}}\t{{{{.StarCount}}}}\t{{{{.IsOfficial}}}}' {term}"

# Run command
DOCKER_RUN_DETACHED = "docker run -d --restart {restart_policy}{name}{ports}{envs}{volumes}{network}{extra_args}{image}{command}"

#!/bin/sh
# Starts locally or in Docker on port 8889.
set -eu

IMAGE_NAME="ghcr.io/al4xdev/alex-tavern:latest"
CONTAINER_NAME="alex-tavern"
INSTALL_MARKER=".installed"
HOST="0.0.0.0"
PORT="8889"

show_help() {
    cat <<EOF
Usage:
  $0 [--host HOST] [--port PORT]
  $0 --install
  $0 --docker
  $0 --entrypoint COMMAND [ARGS...]
  $0 --help

Modes:
  No arguments    Install if needed, then start locally on port 8889.
  --install       Install dependencies and set up the default Experience.
                  Create .installed on success, without starting the server.
  --docker        Pull the latest image and start the Docker container.
  --entrypoint    Check data directory permissions and execute COMMAND.
                  Used automatically inside the Docker image.
  -h, --help      Show this help and exit.

Local options:
  --host HOST     Bind address or hostname (default: 0.0.0.0).
  --port PORT     TCP port from 1 to 65535 (default: 8889).
                  These options cannot be combined with other modes.

Examples:
  $0
  $0 --host 127.0.0.1 --port 9000
  $0 --install
  $0 --docker
  $0 --entrypoint python -m backend_frontend.http.supervisor

Environment:
  ROLEPLAY_DATA_DIR  Data directory for configuration, sessions, plugins and logs
                     (default: .data; relative paths resolve from this
                     script's directory).
  HOST, PORT         Read by the server; set from --host/--port in local mode
                     and by the Docker image.
EOF
}

fail() {
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

usage_error() {
    printf 'Error: %s\n' "$1" >&2
    printf "Run '%s --help' for usage.\n" "$0" >&2
    exit 2
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command '$1' was not found in PATH."
}

install_local() {
    require_command uv
    echo "Installing Alex Tavern..."
    echo "Creating virtual environment and installing dependencies..."
    uv sync

    echo "Setting up the default Experience and configuration..."
    # Same boot/open path as the server, under the supervisor so a blamed plugin is retried
    # without it (exit 76) exactly as at startup.
    uv run python -c "import sys
from backend_frontend.http.supervisor import supervise
raise SystemExit(supervise([sys.executable, '-m', 'backend_frontend.http.install'], boot_retries=32))"

    touch "$INSTALL_MARKER"
    echo "Installation completed successfully. Run ./start.sh to start the server."
}

parse_local_options() {
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --host)
                [ "$#" -ge 2 ] || usage_error "--host requires a value."
                case "$2" in
                    ""|-*|*[!a-zA-Z0-9.:%_-]*)
                        usage_error "--host requires an IP address or hostname."
                        ;;
                esac
                HOST="$2"
                shift 2
                ;;
            --port)
                [ "$#" -ge 2 ] || usage_error "--port requires a value."
                case "$2" in
                    ""|*[!0-9]*) usage_error "--port must be an integer from 1 to 65535." ;;
                esac
                [ "${#2}" -le 5 ] && [ "$2" -ge 1 ] && [ "$2" -le 65535 ] ||
                    usage_error "--port must be an integer from 1 to 65535."
                PORT="$2"
                shift 2
                ;;
            --install|--docker|--entrypoint|-h|--help)
                usage_error "Local --host and --port options cannot be combined with '$1'."
                ;;
            -*) usage_error "Unknown option '$1'." ;;
            *) usage_error "Unexpected argument '$1'." ;;
        esac
    done
}

start_local() {
    parse_local_options "$@"
    if [ ! -f "$INSTALL_MARKER" ]; then
        install_local
    fi
    require_command uv
    # The server reads its bind address from HOST and PORT; the supervisor relaunches the
    # child on exit 75 (restart) and 76 (boot retry after a plugin blame).
    export HOST PORT
    exec uv run python -m backend_frontend.http.supervisor
}

check_data_permissions() {
    data_dir="${ROLEPLAY_DATA_DIR:-.data}"
    if ! touch "$data_dir/.permissions_test" 2>/dev/null; then
        echo "Error: The directory $data_dir (from $(pwd)) is not writable by the container user." >&2
        echo "Container User details: UID=$(id -u), GID=$(id -g)" >&2
        echo "Please ensure the host directory mounted to /app/.data is writable by this user." >&2
        exit 1
    fi
    rm -f "$data_dir/.permissions_test"
}

start_entrypoint() {
    [ "$#" -gt 0 ] || usage_error "--entrypoint requires a command."
    case "$1" in
        ""|-*) usage_error "--entrypoint requires a command name, not an empty argument or option." ;;
    esac
    require_command "$1"
    check_data_permissions
    exec "$@"
}

remove_existing_container() {
    if [ "$(docker ps -aq -f name=^/${CONTAINER_NAME}$)" ]; then
        echo "Stopping and removing existing container..."
        docker stop "$CONTAINER_NAME" >/dev/null 2>&1
        docker rm "$CONTAINER_NAME" >/dev/null 2>&1
    fi
}

start_docker() {
    require_command docker
    # The host data directory (ROLEPLAY_DATA_DIR, else .data) is mounted at the image's
    # /app/.data; docker -v needs an absolute path.
    mkdir -p "${ROLEPLAY_DATA_DIR:-.data}"
    host_data_dir="$(cd "${ROLEPLAY_DATA_DIR:-.data}" && pwd)"

    echo "Pulling latest image: $IMAGE_NAME..."
    docker pull "$IMAGE_NAME"
    remove_existing_container

    # Build optional Docker arguments without shell word splitting.
    set --
    if command -v id >/dev/null 2>&1; then
        set -- -u "$(id -u):$(id -g)"
    fi

    echo "Starting $CONTAINER_NAME in background..."
    docker run -d \
        --name "$CONTAINER_NAME" \
        --network host \
        "$@" \
        -v "$host_data_dir:/app/.data" \
        --restart unless-stopped \
        "$IMAGE_NAME"

    echo "Alex Tavern is running in Docker."
}

main() {
    cd "$(dirname "$0")" || fail "Could not access the script directory."

    if [ "$#" -eq 0 ]; then
        start_local
    fi

    case "$1" in
        --install)
            [ "$#" -eq 1 ] || usage_error "--install does not accept additional arguments."
            install_local
            ;;
        -h|--help)
            [ "$#" -eq 1 ] || usage_error "$1 does not accept additional arguments."
            show_help
            ;;
        --docker)
            [ "$#" -eq 1 ] || usage_error "--docker does not accept additional arguments."
            start_docker
            ;;
        --entrypoint)
            shift
            start_entrypoint "$@"
            ;;
        --host|--port)
            start_local "$@"
            ;;
        -*)
            usage_error "Unknown option '$1'."
            ;;
        *)
            usage_error "Unexpected argument '$1'. Local mode does not accept arguments."
            ;;
    esac
}

main "$@"

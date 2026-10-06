#!/bin/sh
# Starts locally or in Docker on port 8889.
set -eu

IMAGE_NAME="ghcr.io/al4xdev/alex-tavern:latest"
CONTAINER_NAME="alex-tavern"
INSTALL_MARKER=".installed"

show_help() {
    cat <<EOF
Usage:
  $0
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

Examples:
  $0
  $0 --install
  $0 --docker
  $0 --entrypoint python -m src.supervisor --host 0.0.0.0 --port 8889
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
    uv run python -c "from src.runtime_bootstrap import prepare_runtime_config; prepare_runtime_config()"

    touch "$INSTALL_MARKER"
    echo "Installation completed successfully. Run ./start.sh to start the server."
}

start_local() {
    if [ ! -f "$INSTALL_MARKER" ]; then
        install_local
    fi
    require_command uv
    exec uv run python -m src.supervisor --host 0.0.0.0 --port 8889
}

check_data_permissions() {
    if ! touch .data/.permissions_test 2>/dev/null; then
        echo "Error: The directory $(pwd)/.data is not writable by the container user." >&2
        echo "Container User details: UID=$(id -u), GID=$(id -g)" >&2
        echo "Please ensure the host directory mounted to /app/.data is writable by this user." >&2
        exit 1
    fi
    rm -f .data/.permissions_test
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
    mkdir -p .data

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
        -v "$(pwd)/.data:/app/.data" \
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
        -*)
            usage_error "Unknown option '$1'."
            ;;
        *)
            usage_error "Unexpected argument '$1'. Local mode does not accept arguments."
            ;;
    esac
}

main "$@"

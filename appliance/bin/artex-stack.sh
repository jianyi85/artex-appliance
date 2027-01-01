#!/usr/bin/env bash
# Start, stop and inspect the ARTEX Compose stack.
set -euo pipefail

APPLIANCE_DIR="${ARTEX_APPLIANCE_DIR:-/opt/artex-appliance}"
STATE_DIR="${ARTEX_APPLIANCE_STATE_DIR:-/var/lib/artex-appliance}"
COMPOSE_FILE="$APPLIANCE_DIR/compose/docker-compose.ghcr.yml"
OVERLAY="$APPLIANCE_DIR/compose/appliance-overlay.yml"
ENV_FILE="$STATE_DIR/.env"
PROJECT="artex-appliance"

compose() {
  docker compose -p "$PROJECT" --project-directory "$STATE_DIR" \
    -f "$COMPOSE_FILE" -f "$OVERLAY" --env-file "$ENV_FILE" "$@"
}

usage() {
  echo "usage: artex-stack.sh {up|down|restart|status|logs [N]}" >&2
  exit 2
}

cmd="${1:-}"
case "$cmd" in
  up)
    compose up -d --pull never
    ;;
  down)
    compose down --remove-orphans
    ;;
  restart)
    compose down --remove-orphans
    compose up -d --pull never
    ;;
  status)
    compose ps -a
    ;;
  logs)
    tail_n="${2:-100}"
    compose logs --tail="$tail_n" --no-color artex
    ;;
  *)
    usage
    ;;
esac

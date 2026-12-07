#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker compose -f docker/acceptance/docker-compose.yml --env-file .env.acceptance down

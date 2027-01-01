#!/usr/bin/env bash
# Pull the three repos and rebuild when any of them moved. `deploy.sh force` rebuilds regardless.
# Cron: */5 * * * * /opt/swiftpass/backend/deploy/deploy.sh >> $HOME/deploy.log 2>&1
set -euo pipefail

main() {  # wrapped so that pulling a new version of this file cannot change a running script
  local deploy root stamp now
  deploy=$(cd "$(dirname "$0")" && pwd)
  root=$(cd "$deploy/../.." && pwd)
  stamp=$root/.deployed

  exec 9>"$root/.deploy.lock"
  flock -n 9 || exit 0  # a build is still running

  for r in backend frontend models; do git -C "$root/$r" pull --ff-only -q; done
  now=$(for r in backend frontend models; do git -C "$root/$r" rev-parse HEAD; done)
  if [ "${1:-}" != force ] && [ "$now" = "$(cat "$stamp" 2>/dev/null)" ]; then exit 0; fi

  date
  docker compose -f "$deploy/docker-compose.prod.yml" --env-file "$deploy/.env" up -d --build
  echo "$now" > "$stamp"  # only after success, so a failed build is retried
}
main "$@"; exit

#!/usr/bin/env bash
# Sourced by bin/build-docker.sh and bin/uninstall.sh; never run directly.
#
# mac_override ROOT_DIR  -> prints the macOS compose override for the engine
# the docker CLI currently talks to:
#   Kiri            deploy/mac-kiri.yml  (bridge network + host.docker.internal;
#                   Kiri host networking stays inside its VM)
#   Docker Desktop  deploy/mac-host.yml  (Docker Desktop 4.34+ host networking)
# SIDELOOP_MAC_ENGINE=kiri|desktop forces one (e.g. engine not running yet).

mac_engine() {
  case "${SIDELOOP_MAC_ENGINE:-}" in
    kiri|desktop) printf '%s\n' "$SIDELOOP_MAC_ENGINE"; return ;;
    '') ;;
    *) echo "SIDELOOP_MAC_ENGINE must be kiri or desktop, not: $SIDELOOP_MAC_ENGINE" >&2; return 2 ;;
  esac
  if [[ "$(docker info --format '{{.OperatingSystem}}' 2>/dev/null)" == Kiri ]]; then
    echo kiri
  else
    echo desktop
  fi
}

mac_override() {
  local engine
  engine="$(mac_engine)" || return
  if [[ "$engine" == kiri ]]; then
    printf '%s\n' "$1/deploy/mac-kiri.yml"
  else
    printf '%s\n' "$1/deploy/mac-host.yml"
  fi
}

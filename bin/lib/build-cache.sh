#!/usr/bin/env bash
# Sourced by bin/build-docker.sh on Kiri; never run directly. Bash 3.2 compatible.
#
# The on-disk BuildKit cache (deploy/mac-kiri.yml) only grows: Docker never
# prunes a local cache folder. Past SIDELOADER_BUILD_CACHE_MAX_GB (default 8)
# one build reads the old folder and writes a fresh one; after it succeeds the
# fresh folder takes over and the old one goes to the Trash. The cache is never
# lost, and rotation costs one full cache export.

build_cache_trash() {  # PATH -> macOS Trash (Finder, so "Put Back" works)
  [[ -e "$1" ]] || return 0
  osascript -e "tell application \"Finder\" to delete POSIX file \"$1\"" >/dev/null 2>&1 && return 0
  mv "$1" "$HOME/.Trash/$(basename "$1")-$(date +%Y%m%d-%H%M%S)"
}

build_cache_prepare() {  # CACHE_DIR; exports the compose cache paths
  local dir="$1" max_kb size_kb
  max_kb=$(( ${SIDELOADER_BUILD_CACHE_MAX_GB:-8} * 1024 * 1024 ))
  mkdir -p "$dir"
  export SIDELOADER_BUILD_CACHE_FROM="$dir" SIDELOADER_BUILD_CACHE_TO="$dir"
  BUILD_CACHE_ROTATE=false
  size_kb=$(du -sk "$dir" 2>/dev/null | awk '{ print $1 }')
  if (( ${size_kb:-0} > max_kb )); then
    build_cache_trash "$dir.new"   # leftover from an interrupted rotation
    mkdir -p "$dir.new"
    export SIDELOADER_BUILD_CACHE_TO="$dir.new"
    BUILD_CACHE_ROTATE=true
    printf 'Build cache is %s GB (limit %s GB): writing a fresh copy this build.\n' \
      "$(( size_kb / 1024 / 1024 ))" "${SIDELOADER_BUILD_CACHE_MAX_GB:-8}"
  fi
}

build_cache_finish() {  # CACHE_DIR; call only after a successful build
  local dir="$1"
  [[ "${BUILD_CACHE_ROTATE:-false}" == true ]] || return 0
  if [[ -f "$dir.new/index.json" ]]; then
    build_cache_trash "$dir" && mv "$dir.new" "$dir" && echo 'Build cache rotated; the old copy is in the Trash.'
  else
    echo 'Build cache export did not finish; keeping the existing cache.' >&2
  fi
}

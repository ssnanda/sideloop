#!/usr/bin/env bash
# Build and start SideLoader. Switches are passed on to bin/build-docker.sh.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/bin/build-docker.sh" "$@"

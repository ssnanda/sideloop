#!/usr/bin/env bash
# Sourced by bin/build-docker.sh; never run directly. Bash 3.2 compatible.
#
# timed_build KIND TIMES_FILE LOG_FILE -- COMMAND...
#   Runs COMMAND (the image build), records its duration in TIMES_FILE as
#   "<epoch> <kind> <seconds>", and on a terminal shows one live line:
#     Building image · 119s left · <latest build step>
#   The estimate is the median of the last 3 successful builds of the same
#   KIND (cached / no-cache). Past the estimate it counts "Ns over". With no
#   history it counts elapsed time. Off a terminal, output streams as before.
#   Full build output goes to LOG_FILE (overwritten each build); on failure its
#   last 40 lines are printed.

build_estimate() {  # KIND TIMES_FILE -> seconds, or nothing
  [[ -r "$2" ]] || return 0
  awk -v k="$1" '$2 == k && $3 ~ /^[0-9]+$/ { print $3 }' "$2" | tail -n 3 | sort -n |
    awk '{ v[NR] = $1 } END { if (NR) print v[int((NR + 1) / 2)] }'
}

build_record() {  # KIND TIMES_FILE SECONDS; keeps the last 50 entries
  local tmp="$2.tmp"
  { [[ -r "$2" ]] && tail -n 49 "$2"; printf '%s %s %s\n' "$(date +%s)" "$1" "$3"; } > "$tmp"
  mv "$tmp" "$2"
}

build_clock() {  # SECONDS -> 1m05s / 45s
  if (( $1 >= 60 )); then printf '%dm%02ds' $(( $1 / 60 )) $(( $1 % 60 )); else printf '%ds' "$1"; fi
}

timed_build() {
  local kind="$1" times="$2" log="$3" estimate start rc pid elapsed status step width
  shift 4
  estimate="$(build_estimate "$kind" "$times")"
  start=$(date +%s)
  if [[ ! -t 1 ]]; then
    # pipefail (set by build-docker.sh) keeps the build's exit code through tee.
    ( set -o pipefail; "$@" 2>&1 | tee "$log" ) && rc=0 || rc=$?
  else
    [[ -n "$estimate" ]] && printf 'Estimated build time: %s (median of recent %s builds)\n' "$(build_clock "$estimate")" "$kind"
    "$@" > "$log" 2>&1 &
    pid=$!
    trap 'kill "$pid" 2>/dev/null; printf "\n"; exit 130' INT TERM
    width=$(( $(tput cols 2>/dev/null || echo 100) - 1 ))
    while kill -0 "$pid" 2>/dev/null; do
      elapsed=$(( $(date +%s) - start ))
      if [[ -z "$estimate" ]]; then
        status="$(build_clock "$elapsed") elapsed (first timed build)"
      elif (( elapsed <= estimate )); then
        status="$(( estimate - elapsed ))s left"
      else
        status="$(( elapsed - estimate ))s over estimate"
      fi
      # Latest BuildKit step, e.g. "#12 [altserver 2/3] RUN git clone ...".
      step="$(grep -E '^#[0-9]+ \[' "$log" 2>/dev/null | tail -n 1 | sed -E 's/^#[0-9]+ //' || true)"
      printf '\r\033[K%s' "$(printf 'Building image · %s · %s' "$status" "$step" | cut -c1-"$width")"
      sleep 1
    done
    wait "$pid" && rc=0 || rc=$?
    trap - INT TERM
    printf '\r\033[K'
  fi
  elapsed=$(( $(date +%s) - start ))
  if (( rc == 0 )); then
    build_record "$kind" "$times" "$elapsed"
    printf 'Image built in %s%s.\n' "$(build_clock "$elapsed")" \
      "${estimate:+ (estimate was $(build_clock "$estimate"))}"
  elif [[ -t 1 ]]; then
    printf 'Image build FAILED after %s. Last lines of %s:\n' "$(build_clock "$elapsed")" "$log" >&2
    tail -n 40 "$log" >&2
  fi
  return "$rc"
}

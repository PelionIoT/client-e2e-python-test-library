#!/usr/bin/env bash
# nucloud-setup: stamped from IzumaNetworks/nucloud templates/setup.sh; identical in every repo.
# ./setup.sh [setup.sh options]: prepare this workstation for this repository, from any directory.
#   1. Nucloud's shared setup for this repository alone: its tools (izmm, Exonet), the stage
#      rooms this host belongs to, this checkout's .izlocal stage base and the build context.
#   2. This repository's own setup, ./setup.local.sh, when it has one.
# The Nucloud checkout is NUCLOUD_DIR, else nucloud under INFRA_ROOT in the nearest
# nucloud.conf above this checkout, else ../nucloud, else ../../INFRA/nucloud.
# `make install` runs this script. Options after ./setup.sh pass to Nucloud's setup.sh.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(sed -n 's/^REPO=//p' "$here/nucloud.env" 2>/dev/null | tail -1)
[[ -n $repo ]] || { echo "error: $here/nucloud.env names no REPO=org/name" >&2; exit 1; }

nucloud_dir() { # the Nucloud checkout this repository uses, or the path where it is expected
    local d=$here conf infra
    if [[ -n ${NUCLOUD_DIR:-} ]]; then echo "$NUCLOUD_DIR"; return; fi
    while d=$(dirname "$d"); [[ $d != / ]]; do
        if [[ -f $d/nucloud.conf ]]; then conf=$d/nucloud.conf; break; fi
    done
    if [[ -n ${conf:-} ]]; then
        infra=$(sed -n 's/^INFRA_ROOT=//p' "$conf" | tail -1)
        [[ -z $infra || ! -d $infra/nucloud ]] || { echo "$infra/nucloud"; return; }
    fi
    for d in "$(dirname "$here")/nucloud" "$(dirname "$(dirname "$here")")/INFRA/nucloud"; do
        [[ ! -x $d/setup.sh ]] || { echo "$d"; return; }
    done
    if [[ -n ${conf:-} && -n ${infra:-} ]]; then echo "$infra/nucloud"; else echo "$(dirname "$here")/nucloud"; fi
}

if [[ ${NUCLOUD_SHARED_DONE:-} != 1 ]]; then
    nucloud=$(nucloud_dir)
    if [[ ! -x $nucloud/setup.sh ]]; then
        echo "error: no Nucloud checkout at $nucloud; clone it there (git clone git@github.com:IzumaNetworks/nucloud.git $nucloud) or set NUCLOUD_DIR, then rerun ./setup.sh" >&2
        exit 1
    fi
    NUCLOUD_FROM_CONSUMER=1 NUCLOUD_CONSUMER_DIR=$here "$nucloud/setup.sh" --yes --repo "$repo" "$@"
fi
if [[ -f $here/setup.local.sh ]]; then
    echo "==> ${repo##*/}: ./setup.local.sh"
    (cd "$here" && bash ./setup.local.sh)
else
    echo "==> ${repo##*/}: no setup of its own (setup.local.sh)"
fi

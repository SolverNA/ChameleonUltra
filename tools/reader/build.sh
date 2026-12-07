#!/usr/bin/env bash
# Build and package only the Chameleon Ultra application; never flash a device.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
image=ghcr.io/rfidresearchgroup/chameleonultra-fw-builder@sha256:64fc299081453440d88dbc03b13cd39a63154830d62de744fb291f74c3fa9efc
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 0 ]] || fail 'Usage: tools/reader/build.sh'
[[ -d "$repo/.git" ]] || fail 'Use a normal full clone, not a linked worktree.'
cd -- "$repo"
[[ $(git rev-parse --is-shallow-repository) == false ]] || fail 'Use a full clone with upstream version tags.'

inputs=(firmware/application firmware/common firmware/Makefile.defs firmware/nrf52_sdk hardware resource)
[[ -z $(git status --porcelain --untracked-files=all -- "${inputs[@]}") ]] || fail 'Commit or discard dirty build inputs before building.'
source_commit=$(git log -1 --format=%H -- "${inputs[@]}")
version=$(git describe --abbrev=7 --tags --match 'v*.*' "$source_commit")
tag=$(git describe --abbrev=0 --tags --match 'v*.*' "$source_commit")
build_uid=$(id -u)
build_gid=$(id -g)
docker image inspect "$image" >/dev/null 2>&1 || fail "Pull the pinned image first: docker pull $image"
common=(--rm --pull=never --network=none --mount "type=bind,src=$repo,dst=/work"
        --env GIT_CONFIG_COUNT=1 --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0=/work)
printf 'Application source: %s (%s)\n' "$source_commit" "$version"

docker run "${common[@]}" --user "$build_uid:$build_gid" --workdir /work/firmware/application \
    "$image" bash -ceu '
    make clean CURRENT_DEVICE_TYPE=ultra GIT_VERSION="$1" APP_FW_SEMVER="$2"
    make -j"$(nproc)" CURRENT_DEVICE_TYPE=ultra GIT_VERSION="$1" APP_FW_SEMVER="$2"
' -- "$version" "${tag#v}"

# nrfutil and its installed plugins live in the image root account.
docker run "${common[@]}" --user 0:0 --workdir /work/firmware/objects \
    "$image" bash -ceu '
    nrfutil nrf5sdk-tools pkg generate \
        --hw-version 0 --application application.hex --application-version 1 \
        --sd-req 0x0100 --key-file /work/resource/dfu_key/chameleon.pem \
        ultra-dfu-app.zip
    chown "$1:$2" -- ultra-dfu-app.zip
' -- "$build_uid" "$build_gid"
printf 'Application-only DFU: firmware/objects/ultra-dfu-app.zip\n'

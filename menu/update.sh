#!/bin/bash
# Only run in response to a click. Use GitHub over HTTPS and pin the exact
# lightweight version tag shown in the confirmation before building anything.
set -euo pipefail
umask 077
export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
repo=https://github.com/SamSpring/T32X.git
rule='^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$'
[[ "$2" =~ $rule ]]
rank() { local IFS=.; local parts=($1); printf '%06d%06d%06d' "${parts[@]}"; }
git_safe() {
    /usr/bin/git -c http.followRedirects=false -c http.lowSpeedLimit=32 -c http.lowSpeedTime=15 \
        -c credential.helper= -c core.hooksPath=/dev/null -c protocol.allow=never -c protocol.https.allow=always "$@"
}
case "$1" in
check)
    tags=$(git_safe ls-remote --tags --refs "$repo" 'v*')
    best="$2"
    found=''
    while read -r id ref; do
        name=${ref#refs/tags/v}
        if [[ "$name" =~ $rule && "$id" =~ ^[a-f0-9]{40}$ && $(rank "$name") > $(rank "$best") ]]; then
            best=$name
            found=$id
        fi
    done <<<"$tags"
    if [[ -n $found ]]; then echo "$best $found"; fi
    ;;
install)
    [[ "$3" =~ $rule && "$4" =~ ^[a-f0-9]{40}$ && $(rank "$3") > $(rank "$2") ]]
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    git_safe clone -q --depth 1 --branch "v$3" --single-branch --no-checkout -- "$repo" "$work/source" >&2
    cd "$work/source"
    [[ $(git_safe rev-parse HEAD) = "$4" && $(git_safe rev-parse "refs/tags/v$3") = "$4" ]]
    git_safe checkout --quiet --detach "$4" >&2
    [[ "$(cat VERSION)" = "$3" ]]
    /bin/bash install.sh --update >&2
    ;;
*) exit 2 ;;
esac

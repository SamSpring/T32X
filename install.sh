#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
base="$HOME/Library/Application Support/T32X"
apps="$HOME/Applications"
app="$apps/T32X.app"
mkdir -p "$base" "$apps"
[[ -O "$base" && ! -L "$base" && ! -L "$app" ]]
if [[ -e "$app" ]]; then
    [[ "${1:-}" = --update ]] || { echo 'Use Check for Updates in the installed menu.'; exit 1; }
    [[ $(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$app/Contents/Info.plist") = io.github.samspring.t32x ]]
fi
build=$(mktemp -d "$apps/.t32x-build.XXXXXX")
trap 'rm -rf -- "$build"' EXIT
/bin/bash build.sh "$build"
version=$(cat VERSION)
# The support directory and pairing are separate from replaceable source.
if [[ ! -f "$base/bridge.path" ]]; then
    python3 -I -c 'import sys; assert sys.version_info >= (3, 11), "Requires Python 3.11 or newer"'
    [[ -x "$HOME/.t3/bin/t3" && -d "/Applications/T3 Code (Beta).app" && -d "/Applications/ChatGPT.app" ]] || {
        echo 'Check T3 Code (Beta), its command-line tool and the Codex desktop installation.'; exit 1; }
    mkdir -p "$base/versions" "$base/data"
    folder=$(mktemp -d "$base/versions/$version.XXXXXX")
    cp -R bin t32x tests requirements.txt "$folder/"
    python3 -I -m venv "$folder/.venv"
    "$folder/.venv/bin/python" -I -m pip install --disable-pip-version-check -r "$folder/requirements.txt"
    (cd "$folder"; .venv/bin/python -B -m unittest discover -s tests)
    [[ ! -e "$base/current" || -L "$base/current" ]]
    ln -s "$folder" "$folder/pointer"
fi
if [[ -d "$app" ]]; then
    backup=$(mktemp -d "$base/previous.XXXXXX")
    mv "$app" "$backup/T32X.app"
fi
if ! mv "$build/T32X.app" "$app"; then
    if [[ -n "${backup:-}" ]]; then mv "$backup/T32X.app" "$app"; fi
    exit 1
fi
if [[ -n "${folder:-}" ]] && ! mv -fh "$folder/pointer" "$base/current"; then
    mv "$app" "$build/T32X.app"
    if [[ -n "${backup:-}" ]]; then mv "$backup/T32X.app" "$app"; fi
    exit 1
fi
if [[ "${1:-}" != --update ]]; then /usr/bin/open "$app"; fi

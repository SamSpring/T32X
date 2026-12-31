#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
version=$(cat VERSION)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
dest=${1:?Supply a fresh build directory}/T32X.app
if [[ -e "$dest" ]]; then echo 'Use an empty build directory.' >&2; exit 1; fi
mkdir -p "$dest/Contents/"{MacOS,Resources}
sed "s/APPVERSION/$version/g" menu/Info.plist >"$dest/Contents/Info.plist"
resources="$dest/Contents/Resources"
cp menu/update.sh menu/T32XTemplate.pdf docs/wordmark.svg "$resources/"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
/usr/bin/xcrun swift menu/icons/build.swift menu/icons/Stacked.svg "$work/AppIcon.iconset"
/usr/bin/iconutil -c icns "$work/AppIcon.iconset" -o "$resources/AppIcon.icns"
MACOSX_DEPLOYMENT_TARGET=14.0 /usr/bin/xcrun swiftc -swift-version 5 -parse-as-library -O menu/*.swift -o "$dest/Contents/MacOS/T32X"
/usr/bin/codesign --force --sign - --options runtime "$dest"
/usr/bin/codesign --verify --strict "$dest"

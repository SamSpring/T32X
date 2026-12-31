#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
version=$(cat VERSION)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
dest=${1:?Supply a fresh build directory}/T32X.app
if [[ -e "$dest" ]]; then echo 'Use an empty build directory.' >&2; exit 1; fi
mkdir -p "$dest/Contents/"{MacOS,Resources}
sed "s/APPVERSION/$version/g" menu/Info.plist >"$dest/Contents/Info.plist"
cp menu/update.sh "$dest/Contents/Resources/update.sh"
MACOSX_DEPLOYMENT_TARGET=14.0 /usr/bin/xcrun swiftc -swift-version 5 -parse-as-library -O menu/*.swift -o "$dest/Contents/MacOS/T32X"
/usr/bin/codesign --force --sign - --options runtime "$dest"
/usr/bin/codesign --verify --strict "$dest"

#!/bin/bash
# Builds "Ambertile.app" into the folder given. Needs Apple's command line tools.
set -euo pipefail
mkdir -p "$1"
bundle="$(cd "$1" && pwd)/Ambertile.app"
cd "$(dirname "$0")"
app="$bundle/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
swiftc -swift-version 6 -O -target "$(uname -m)-apple-macos14.5" Sources/*.swift -o "$app/MacOS/Ambertile"
cp Resources/Info.plist "$app/"
# The plugin's version, so that Settings tells which code the app was built from.
version=$(plutil -extract version raw ../.claude-plugin/plugin.json)
plutil -replace CFBundleShortVersionString -string "$version" "$app/Info.plist"
plutil -replace CFBundleVersion -string "$version" "$app/Info.plist"
cp Resources/{select-tab.groovy,statusline.py,statusline-bridge} "$app/Resources/"
# Its notifications play these. macOS only looks for them in the app or in the user's own library.
cp /System/Library/Sounds/{Blow,Glass,Hero}.aiff "$app/Resources/"
icons=$(mktemp -d)
trap 'rm -rf "$icons"' EXIT
mkdir "$icons/AppIcon.iconset"
"$app/MacOS/Ambertile" --icon "$icons/AppIcon.iconset"
iconutil -c icns "$icons/AppIcon.iconset" -o "$app/Resources/AppIcon.icns"
codesign --force --sign - "$bundle"

#!/bin/bash
# Builds the app, puts it in Applications in place of an older one, and opens it.
#
#     install.sh [folder to put it in]
set -euo pipefail
cd "$(dirname "$0")"
fail() { echo "$1" >&2; exit 1; }

[ "$(uname)" = Darwin ] || fail "The app is only for macOS. The dashboard in a browser shows the same sessions."
IFS=. read -r major minor _ <<< "$(sw_vers -productVersion)."
[ "$major" -gt 14 ] || { [ "$major" -eq 14 ] && [ "${minor:-0}" -ge 5 ]; } || fail "The app needs macOS 14.5 or later."
# Without them, swiftc would only open a dialog of macOS's.
xcode-select -p >/dev/null 2>&1 || fail "The app needs Apple's command line tools. Run 'xcode-select --install', and try again when that is done."

# Only an administrator can write to the first.
applications=${1:-/Applications}
[ -n "${1:-}" ] || [ -w "$applications" ] || applications="$HOME/Applications"
app="$applications/Ambertile.app"
# Next to it, so that each step of the swap is only a rename.
new="$applications/.Ambertile.new.app"
old="$applications/.Ambertile.old.app"

# Whatever goes wrong, the app that was there is there again, and runs if it did.
was_running=
finish() {
    status=$?
    if [ ! -e "$app" ] && [ -e "$old" ]; then mv "$old" "$app"; fi
    if [ -e "$app" ]; then rm -rf "$old"; fi
    rm -rf "$temp" "$new"
    if [ "$status" -ne 0 ] && [ -n "$was_running" ] && [ -e "$app" ]; then open "$app"; fi
}
temp=$(mktemp -d)
trap finish EXIT

# The slow part, and the copying, are done while the old one still runs.
./build.sh "$temp"
mkdir -p "$applications"
rm -rf "$new"
mv "$temp/Ambertile.app" "$new"

is_running() { pgrep -U "$UID" -x Ambertile >/dev/null; }
if is_running; then
    was_running=yes
    pkill -U "$UID" -x Ambertile || true
    for _ in {1..50}; do
        is_running || break
        sleep 0.1
    done
    ! is_running || fail "The app that is running didn't quit. Quit it yourself, and try again."
fi
if [ -e "$app" ]; then
    rm -rf "$old"
    mv "$app" "$old"
fi
mv "$new" "$app"
open "$app"
echo "Ambertile $(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist") is in $applications and running."

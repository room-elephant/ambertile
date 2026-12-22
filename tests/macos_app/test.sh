#!/bin/bash
# Tests the macOS app's code, all but what needs a click. Needs only Apple's command line tools.
set -euo pipefail
cd "$(dirname "$0")"
app=../../plugins/ambertile/app
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
# The app's own main.swift would start it.
sources=()
for source in "$app"/Sources/*.swift; do
    [ "$(basename "$source")" = main.swift ] || sources+=("$source")
done
# Sessions from the real engine, so that a field it renames is noticed here.
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$out" python3 ../mock_dashboard.py --no-open >/dev/null
swiftc -swift-version 6 -target "$(uname -m)-apple-macos14.5" "${sources[@]}" main.swift -o "$out/tests"
"$out/tests" "$(cd "$app" && pwd)/Resources/statusline.py" "$out/home" "$out/ambertile-mock"

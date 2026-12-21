#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then
    echo "Clawd Float requires macOS." >&2
    exit 1
fi
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --test ) ]]; then
    echo "Usage: $0 [--test]" >&2
    exit 2
fi
build="../Clawd Float.app"
opts=(-O)
if [[ "${1:-}" == "--test" ]]; then
    temp=$(mktemp -d)
    trap 'rm -rf "$temp"' EXIT
    build="$temp/Clawd Test.app"
    opts=(-D TEST test.swift)
    python3 fixture.py > "$temp/sample.html"
fi
mkdir -p "$build/Contents/"{MacOS,Resources}
cp Info.plist "$build/Contents/"
if [[ "${1:-}" == "--test" ]]; then
    plutil -replace CFBundleIdentifier -string local.clawdstudio.float.tests "$build/Contents/Info.plist"
fi
cp panel.js "$build/Contents/Resources/"
swiftc main.swift "${opts[@]}" -o "$build/Contents/MacOS/ClawdFloat"
codesign --force --sign - "$build"
codesign --verify --strict "$build"
if [[ "${1:-}" == "--test" ]]; then
    "$build/Contents/MacOS/ClawdFloat" "$temp/sample.html"
fi

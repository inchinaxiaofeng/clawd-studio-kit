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
temp=$(mktemp -d)
trap 'python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$temp"' EXIT
build="$temp/Clawd Float.app"
mkdir -p "$build/Contents/MacOS"
cp Info.plist "$build/Contents/"
opts=(-O)
if [[ "${1:-}" == "--test" ]]; then
    opts=(-D TEST test.swift)
    plutil -replace CFBundleIdentifier -string local.clawdstudio.float.tests "$build/Contents/Info.plist"
fi
swiftc main.swift Model.swift Views.swift SharedIsland.swift Antigravity.swift CodexThreads.swift Attention.swift "${opts[@]}" -o "$build/Contents/MacOS/ClawdFloat"
codesign --force --sign - "$build"
codesign --verify --strict "$build"
if [[ "${1:-}" == "--test" ]]; then
    python3 -IB fixture.py "$build/Contents/MacOS/ClawdFloat"
else
    if [[ -e "../Clawd Float.app" ]]; then
        [[ -f "../Clawd Float.app/Contents/MacOS/ClawdFloat" && ! -L "../Clawd Float.app" ]] || exit 1
        mv "../Clawd Float.app" "$temp/previous.app"
    fi
    if ! mv "$build" "../Clawd Float.app"; then
        [[ ! -e "$temp/previous.app" ]] || mv "$temp/previous.app" "../Clawd Float.app"
        exit 1
    fi
fi

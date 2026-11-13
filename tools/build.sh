#!/bin/sh
set -eu
DEALPILOT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEALPILOT_TOOLS=${DEALPILOT_TOOLCHAIN_DIR:-"$DEALPILOT_ROOT/../DealPilot-Vision2/.toolchain"}
if [ -z "${JAVA_HOME:-}" ] && [ -d "$DEALPILOT_TOOLS/jdk/Contents/Home" ]; then
    export JAVA_HOME="$DEALPILOT_TOOLS/jdk/Contents/Home"
fi
if [ -z "${GRADLE_USER_HOME:-}" ] && [ -d "$DEALPILOT_TOOLS" ]; then
    export GRADLE_USER_HOME="$DEALPILOT_TOOLS/gradle-user-home"
fi
if [ -z "${DEALPILOT_BUILD_PYTHON:-}" ]; then
    DEALPILOT_PYTHON=$(command -v python3.11 || true)
    if [ -z "$DEALPILOT_PYTHON" ]; then
        DEALPILOT_PYTHON="$HOME/.local/share/uv/python/cpython-3.11-macos-aarch64-none/bin/python3.11"
    fi
    if [ -x "$DEALPILOT_PYTHON" ]; then export DEALPILOT_BUILD_PYTHON="$DEALPILOT_PYTHON"; fi
fi
cd "$DEALPILOT_ROOT"
"${DEALPILOT_BUILD_PYTHON:-python3}" "$DEALPILOT_ROOT/tools/prepare_dependencies.py"
if [ -x "$DEALPILOT_TOOLS/gradle-8.11.1/bin/gradle" ]; then
    exec "$DEALPILOT_TOOLS/gradle-8.11.1/bin/gradle" "$@"
fi
exec "$DEALPILOT_ROOT/gradlew" "$@"

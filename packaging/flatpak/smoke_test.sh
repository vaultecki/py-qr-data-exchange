#!/bin/sh
# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

# Starts the installed Flatpak with exactly the permissions it ships with.
# Needs an X display (e.g. xvfb-run) and a D-Bus session (e.g. dbus-run-session).

set -eu

here=$(dirname "$0")
runtime_dir=$(mktemp -d)
chmod 700 "$runtime_dir"
export XDG_RUNTIME_DIR="$runtime_dir"
socket_pid=
trap '[ -z "$socket_pid" ] || kill "$socket_pid" 2>/dev/null || true; rm -rf "$runtime_dir"' EXIT

# Pretend to be a Wayland session: Flatpak only looks for the socket. Permissions like
# fallback-x11 behave differently there, which once kept the app from starting.
export WAYLAND_DISPLAY=wayland-0
python3 -c '
import socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[1])
time.sleep(600)
' "$runtime_dir/wayland-0" &
socket_pid=$!
timeout 10 sh -c 'until [ -S "$1" ]; do sleep 0.1; done' _ "$runtime_dir/wayland-0"

timeout 120 flatpak run --cwd=/ --command=python3 \
    io.github.vaultecki.PyQRDataExchange - < "$here/smoke_test.py"

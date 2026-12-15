#!/bin/sh
# Use a private checkout. Leave existing checkouts and shell profiles alone.
install_assistant() {
    set -eu
    umask 077
    dir=${HOME:?Set HOME to your home directory}/ansi-assistant
    for cmd in git python3; do
        if ! command -v "$cmd" >/dev/null; then
            echo "Install Git and Python 3.10 or later, then retry." >&2
            exit 1
        fi
    done
    if ! mkdir "$dir"; then
        echo "Choose a fresh directory or resume your checkout with cd ~/ansi-assistant && ./ansi-assistant setup --chat-only" >&2
        exit 1
    fi
    if ! git clone --branch main https://github.com/rlouf/ansi-assistant.git "$dir"; then
        rmdir "$dir" 2>/dev/null || true
        exit 1
    fi
    cd "$dir"
    echo "Installed in $dir. Resume here with ./ansi-assistant setup --chat-only"
    exec ./ansi-assistant setup --chat-only </dev/tty
}

install_assistant

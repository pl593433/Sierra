#!/bin/zsh
set -e
cd -- "${0:A:h}"

if [[ ! -x .venv/bin/python ]]; then
    print -u2 'Sierra setup is required. Follow the macOS quick start in readme.md.'
    exit 1
fi

exec .venv/bin/python -m core.telegram_personal

#!/bin/zsh
set -e
cd -- "${0:A:h}"

if [[ ! -x .venv/bin/python ]]; then
    print -u2 'Set up Sierra’s Python environment first.'
    exit 1
fi

exec .venv/bin/python -m core.github_integration "$@"

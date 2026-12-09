#!/bin/zsh
set -e
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
    print -u2 'Set up Sierra’s Python environment first.'
    exit 1
fi
exec .venv/bin/python -c 'from actions.x_personal import browser_choice
from core.x_personal import open_manual, handoff_url, XPersonalError
try:
    print(open_manual(handoff_url("home"), browser=browser_choice()))
except XPersonalError as error:
    raise SystemExit(str(error))' 

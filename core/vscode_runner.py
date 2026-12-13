"""Private sandbox-side process supervisor. Sierra owns its stdin control pipe."""

from contextlib import closing
import ctypes
import os
import select
import signal
import subprocess
import sys
import time


def _members(group):
    # macOS Seatbelt permits individual signals to peers in the same sandbox.
    # Enumerate only the process group whose unreaped leader belongs to us.
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    group_only = 2  # PROC_PGRP_ONLY from sys/proc_info.h
    needed = libproc.proc_listpids(group_only, group, None, 0)
    count = max(64, needed // ctypes.sizeof(ctypes.c_int) + 16)
    buffer = (ctypes.c_int * count)()
    size = libproc.proc_listpids(group_only, group, buffer, ctypes.sizeof(buffer))
    return {group, *(pid for pid in buffer[:size // ctypes.sizeof(ctypes.c_int)] if pid > 0)}


def _signal_group(group, sig):
    for pid in _members(group):
        try:
            if os.getpgid(pid) == group:
                os.kill(pid, sig)
        except ProcessLookupError:
            continue


def run(argv, descriptors=()):
    with closing(select.kqueue()) as events:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True, pass_fds=descriptors)
        for descriptor in descriptors:
            os.close(descriptor)
        exited = False
        try:
            events.control([
                select.kevent(child.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                              fflags=select.KQ_NOTE_EXIT),
                select.kevent(sys.stdin.fileno(), filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
            ], 0, 0)
            while True:
                updates = events.control(None, 2, None)
                exited = any(update.filter == select.KQ_FILTER_PROC for update in updates)
                if exited or any(update.filter == select.KQ_FILTER_READ for update in updates):
                    break
        finally:
            # Do not reap the leader until its process group has been signalled.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                _signal_group(child.pid, sig)
                if sig == signal.SIGTERM and not exited:
                    time.sleep(0.15)
            code = child.wait(timeout=2)
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--listener-fd"]:
        raise SystemExit(run(args[2:], (int(args[1]),)))
    raise SystemExit(run(args))

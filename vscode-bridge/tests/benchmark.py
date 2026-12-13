"""Measure Sierra import, idle Python resources, and a deterministic offline command."""

import contextlib
import io
import json
import statistics
import threading
import time

import psutil

process = psutil.Process()
started = time.perf_counter()
import main
from core.background_tasks import BackgroundTasks
from core.offline_agent import OfflineAgent

startup_ms = 1000 * (time.perf_counter() - started)
idle_rss = process.memory_info().rss / 1048576
process.cpu_percent()
time.sleep(1)
idle_cpu = process.cpu_percent()
agent = OfflineAgent()


def latency():
    timings = []
    with contextlib.redirect_stdout(io.StringIO()):
        for _ in range(50):
            start = time.perf_counter_ns()
            agent.execute_text_command("current time")
            timings.append((time.perf_counter_ns() - start) / 1e6)
    return round(statistics.median(timings), 3)


if __name__ == "__main__":
    idle_latency = latency()
    started_job = threading.Event()
    release_job = threading.Event()
    finished_job = threading.Event()
    tasks = BackgroundTasks(lambda _job: finished_job.set())

    def work():
        started_job.set()
        release_job.wait(3)
        return "done"

    started = time.perf_counter()
    tasks.submit("benchmark", "local wait", work)
    assert started_job.wait(2)
    queue_ms = 1000 * (time.perf_counter() - started)
    concurrent_latency = latency()
    started = time.perf_counter()
    release_job.set()
    assert finished_job.wait(2)
    print(json.dumps({
        "import_ms": round(startup_ms, 1),
        "idle_cpu_percent": idle_cpu,
        "idle_RSS_MiB": round(idle_rss, 1),
        "local_command_median_ms": idle_latency,
        "concurrent_local_command_median_ms": concurrent_latency,
        "queue_to_start_ms": round(queue_ms, 3),
        "release_to_notification_ms": round(1000 * (time.perf_counter() - started), 3),
    }))

"""Explicit live GitHub acceptance check using only disposable local skill sources."""

import contextlib
import io
import json
import os
from pathlib import Path
import statistics
import tempfile
import threading
import time
from zipfile import ZipFile
from unittest.mock import patch

import psutil
from docx import Document
from core.background_tasks import BackgroundTasks
from core.offline_agent import OfflineAgent
from core.skill_actions import dispatch

with tempfile.TemporaryDirectory(prefix="sierra-sdie-live-") as folder:
    base = Path(folder).resolve()
    source = base / "skillrepo"
    source.mkdir()
    os.environ["SIERRA_SKILL_SOURCE"] = str(source)
    os.environ["SIERRA_SKILL_STATE"] = str(base / "SkillEngine")
    document = Document()
    document.add_paragraph("Example repository https://github.com/octocat/Hello-World")
    document.save(source / "repositories.docx")
    with ZipFile(source / "website.zip", "w") as zipfile:
        zipfile.writestr("web/skills/accessibility/SKILL.md", """---
name: Accessible website
description: Improve responsive layout and accessible semantic navigation.
categories: [frontend, accessibility]
license: MIT
---
# Accessible website
Use HTML landmarks and descriptive labels for accessibility.
""")
        zipfile.writestr("web/skills/testing/SKILL.md", """---
name: Website browser tests
description: Verify responsive website navigation in Playwright.
categories: [testing]
license: MIT
---
# Website testing
Test keyboard navigation in Playwright.
""")
    finished = threading.Event()
    queue = BackgroundTasks(lambda job: finished.set())
    process = psutil.Process()
    before = process.memory_info().rss / 1048576
    start = time.perf_counter()
    submitted = dispatch("sync", background=queue)
    assert "queued" in submitted["data"]["task"], submitted
    delays = []
    agent = OfflineAgent()
    with contextlib.redirect_stdout(io.StringIO()):
        while not finished.is_set() and len(delays) < 100:
            timestamp = time.perf_counter()
            assert agent.execute_text_command("current time")
            delays.append(1000 * (time.perf_counter() - timestamp))
            time.sleep(0.01)
    assert finished.wait(30)
    sync_ms = 1000 * (time.perf_counter() - start)
    result = dispatch("status")
    assert result["status"] == "ok" and result["data"]["registered_skills"] >= 3, result
    assert all(item["status"] == "ready" for item in result["data"]["sources"]), result
    with patch("core.github_integration.fetch", side_effect=AssertionError("Offline search contacted GitHub")):
        times = []
        for _ in range(20):
            started = time.perf_counter()
            search = dispatch("search", {"query": "website accessibility"})
            times.append(1000 * (time.perf_counter() - started))
            assert search["data"]["items"], search
    chosen = dispatch("select", {"query": "Build responsive website with accessible semantic navigation and browser tests"})
    assert len(chosen["data"]["selected"]) >= 2, chosen
    deadline = time.monotonic() + 2
    while any(thread.name == "SierraBackground-skill-ingestion" for thread in threading.enumerate()):
        assert time.monotonic() < deadline, "The idle skill worker did not exit."
        time.sleep(0.01)
    assert not queue.is_busy()
    print(json.dumps({"registered_skills": result["data"]["registered_skills"], "real_github": True,
                      "processing_ms": round(sync_ms, 1), "cached_query_median_ms": round(statistics.median(times), 3),
                      "offline_command_during_ingestion_median_ms": round(statistics.median(delays), 3),
                      "indexed_process_rss_delta_mib": round(process.memory_info().rss / 1048576 - before, 1),
                      "idle_worker_released": True}, indent=2))

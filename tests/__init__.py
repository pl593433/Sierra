"""Automatic test-process isolation from production user data, DBs, and credentials."""

from __future__ import annotations

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing(force=True)

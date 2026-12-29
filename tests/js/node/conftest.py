"""Shared by all tests of ``js.node``."""

from __future__ import annotations

import signal

import pytest


@pytest.fixture(autouse=True, scope="session")
def _children_can_be_interrupted():
    """A shell starts background jobs with SIGINT ignored, and children keep
    that, so tests that press Ctrl+C would wait for ever.
    """
    ignored = signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    if ignored:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    if ignored:
        signal.signal(signal.SIGINT, signal.SIG_IGN)

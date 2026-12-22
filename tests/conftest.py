"""Shared fixtures.

Points `PERISCOPE_HOME` at a tmp dir for every test so the real
`~/.config/periscope` is never touched (and so audit files from one
test don't leak into another).
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("PERISCOPE_HOME", str(tmp_path / "periscope"))
    yield

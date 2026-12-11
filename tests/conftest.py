"""Tests that need the paper's rubrics use the cached copy (~/.blindspotter/rubrics, after `blindspotter rubrics`)
or a local release zip in BLINDSPOTTER_OSF_ZIP; without either they are skipped, so the suite never downloads."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


@pytest.fixture
def rubrics_available():
    from blindspotter import osf

    cached = all((osf.cache_dir() / n).is_file() for n in osf.FILES)
    if not cached and not os.environ.get("BLINDSPOTTER_OSF_ZIP"):
        pytest.skip("paper rubrics not available: run `blindspotter rubrics` once or set BLINDSPOTTER_OSF_ZIP")

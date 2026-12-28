"""Shared pytest session teardown ensuring Qt/PySide6 C++ objects flush cleanly before exit."""

from __future__ import annotations

import gc
import os

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def _clean_qt_session():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    yield
    app = QApplication.instance()
    if app is not None:
        for w in list(app.topLevelWidgets()):
            try:
                w.close()
                w.deleteLater()
            except Exception:
                pass
        app.processEvents()
        gc.collect()
        app.processEvents()

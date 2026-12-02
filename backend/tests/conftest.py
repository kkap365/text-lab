import pytest

import monitor


@pytest.fixture(autouse=True)
def disable_metrics(monkeypatch):
    monkeypatch.setattr(monitor, "record_request", lambda *a, **k: None)

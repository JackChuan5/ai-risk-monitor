import pytest

from pipeline import fetch


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    """Point every cache at a temp dir and make retries instant, so tests never touch data/."""
    monkeypatch.setattr(fetch, "DATA_DIR", tmp_path)
    monkeypatch.setattr(fetch.time, "sleep", lambda *_: None)
    return tmp_path

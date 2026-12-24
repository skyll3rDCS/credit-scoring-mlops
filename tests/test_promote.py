import json
import urllib.error
import urllib.request

from credit_scoring.deploy.promote import alias_version, find_version, promote


class FakeResponse:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode()

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def fake_api(routes: dict):
    def urlopen(request, timeout):
        for fragment, handler in routes.items():
            if fragment in request.full_url:
                return FakeResponse(handler(request))
        raise AssertionError(f"unexpected url: {request.full_url}")

    return urlopen


def test_find_version_takes_latest(monkeypatch):
    routes = {
        "model-versions/search": lambda r: {
            "model_versions": [{"version": "2"}, {"version": "5"}]
        }
    }
    monkeypatch.setattr(urllib.request, "urlopen", fake_api(routes))
    assert find_version("http://mlflow", "credit-scoring-nn", "nn-1") == "5"


def test_promote_moves_champion_and_keeps_previous(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        if "model-versions/search" in request.full_url:
            return FakeResponse({"model_versions": [{"version": "6"}]})
        if "registered-models/alias?" in request.full_url:
            if "champion" in request.full_url:
                return FakeResponse({"model_version": {"version": "3"}})
            raise urllib.error.HTTPError(request.full_url, 404, "not found", None, None)
        calls.append(json.loads(request.data))
        return FakeResponse({})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    result = promote("http://mlflow", "credit-scoring-nn", "nn-2")
    assert result == {
        "name": "credit-scoring-nn",
        "version": "6",
        "previous": "3",
        "changed": True,
    }
    assert calls == [
        {"name": "credit-scoring-nn", "alias": "champion", "version": "6"},
        {"name": "credit-scoring-nn", "alias": "previous_champion", "version": "3"},
    ]


def test_alias_404_means_unset(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "not found", None, None)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert alias_version("http://mlflow", "credit-scoring-nn", "champion") is None

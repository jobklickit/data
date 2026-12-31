import json

import httpx
import pytest

import jobsearch.local_model as local_model
from jobsearch.config import Settings

POSTING = (
    "Pflegefachkraft (m/w/d)\nArbeitsort: Klinikum   Nord,\nHamburg-Barmbek\n"
    "Teilzeit 20 Std. pro Woche, Vergütung 3.200 € brutto monatlich.\n"
    "Impressum: Musterpflege GmbH, Hauptstraße 1, 10115 Berlin"
)


@pytest.fixture
def model(monkeypatch):
    """Configure the local model and answer requests with ``reply`` (content or callable)."""
    requests = []

    def install(reply, **changes):
        values = {
            "local_model_url": "http://127.0.0.1:8088/v1",
            "local_model_name": "test-model",
            **changes,
        }
        config = Settings(_env_file=None, **values)
        monkeypatch.setattr(local_model, "settings", lambda: config)

        def handler(request):
            requests.append(request)
            if callable(reply):
                return reply(request)
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

        monkeypatch.setattr(local_model, "_transport", httpx.MockTransport(handler))
        return requests

    local_model._cached.cache_clear()
    yield install
    local_model._cached.cache_clear()


def test_disabled_returns_empty_without_request(model):
    requests = model("{}", local_model_url="")
    assert local_model.posting_fields(POSTING) == {}
    assert requests == []


def test_verbatim_values_kept_and_invented_values_dropped(model):
    reply = json.dumps(
        {
            "location": "Klinikum Nord, Hamburg-Barmbek",  # whitespace differs: still verbatim
            "employment": "Teilzeit (20 Stunden)",  # reformatted: dropped
            "salary": "3.200 € brutto monatlich",
            "remote": "ja",  # unknown key: dropped
        }
    )
    requests = model("```json\n" + reply + "\n```")
    assert local_model.posting_fields(POSTING) == {
        "location": "Klinikum Nord, Hamburg-Barmbek",
        "salary": "3.200 € brutto monatlich",
    }
    body = json.loads(requests[0].content)
    assert body["temperature"] == 0
    assert body["model"] == "test-model"
    assert requests[0].url == "http://127.0.0.1:8088/v1/chat/completions"


def test_case_sensitive_match(model):
    model(json.dumps({"employment": "teilzeit 20 Std."}))
    assert local_model.posting_fields(POSTING) == {}


def test_input_is_bounded(model):
    requests = model("{}")
    local_model.posting_fields("x" * 50_000)
    content = json.loads(requests[0].content)["messages"][1]["content"]
    assert len(content) == local_model.MAX_INPUT_CHARS


@pytest.mark.parametrize("reply", ["not json", "[1, 2]", '{"location": 3}', ""])
def test_invalid_output_returns_empty(model, reply):
    model(reply)
    assert local_model.posting_fields(POSTING) == {}


def test_timeout_returns_empty(model):
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    model(slow)
    assert local_model.posting_fields(POSTING) == {}


def test_http_error_and_unreachable_return_empty(model):
    model(lambda request: httpx.Response(500, text="boom"))
    assert local_model.posting_fields(POSTING) == {}
    local_model._cached.cache_clear()

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    model(refused)
    assert local_model.posting_fields(POSTING) == {}


def test_remote_endpoint_is_refused(model):
    requests = model(
        json.dumps({"salary": "3.200 € brutto monatlich"}),
        local_model_url="https://api.example.com/v1",
    )
    assert local_model.posting_fields(POSTING) == {}
    assert requests == []


def test_repeated_page_is_asked_once(model):
    requests = model(json.dumps({"salary": "3.200 € brutto monatlich"}))
    first = local_model.posting_fields(POSTING)
    first["salary"] = "mutated"
    assert local_model.posting_fields(POSTING) == {"salary": "3.200 € brutto monatlich"}
    assert len(requests) == 1

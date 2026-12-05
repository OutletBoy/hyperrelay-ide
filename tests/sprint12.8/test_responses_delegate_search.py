import types
import pytest
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.tools.web_search import WebSearchProviderError
import server.engine_rebuild.providers.responses_delegate_search as rds


class _FakeResp:
    def __init__(self, status_code=200, json_body=None, text=""):
        self.status_code = status_code
        self._json = json_body if json_body is not None else {}
        self.text = text
    def json(self):
        return self._json


class _FakeClient:
    def __init__(self, resp):
        self._resp = resp
        self.captured = {}
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def post(self, url, json=None, headers=None):
        self.captured.update(url=url, json=json, headers=headers)
        return self._resp


def _ctx(model, key="sk-test"):
    # The handler reads only .model + .api_key; duck-type to avoid coupling to
    # the full ToolContext constructor (the real call passes a real ToolContext).
    return types.SimpleNamespace(model=model, api_key=key)


@pytest.fixture
def capture(monkeypatch):
    holder = {}
    def _factory():
        client = _FakeClient(_FakeResp(json_body={"output": []}))
        holder["client"] = client
        return client
    monkeypatch.setattr(rds, "_http_client_factory", _factory)
    return holder


def test_xai_request_has_native_tools_only_no_function_tools(capture):
    rds.responses_delegate_search("weather in Tokyo", _ctx("grok-4-1-fast-reasoning"))
    sent = capture["client"].captured["json"]
    # xAI capable -> web_search + x_search; OpenAI -> web_search only.
    assert sent["tools"] == [{"type": "web_search"}, {"type": "x_search"}]
    assert sent["stream"] is False
    # No agent function-tools on the delegate request (DEFECT-1 surface absent).
    assert all(t.get("type") in ("web_search", "x_search") for t in sent["tools"])
    # Input is a Responses message item with a parts LIST (not a bare string).
    item = sent["input"][0]
    assert item["type"] == "message" and item["role"] == "user"
    assert isinstance(item["content"], list)
    assert capture["client"].captured["url"].endswith("/responses")
    assert capture["client"].captured["headers"]["Authorization"] == "Bearer sk-test"


def test_openai_request_has_web_search_only(capture):
    rds.responses_delegate_search("who won", _ctx("gpt-5.1"))
    assert capture["client"].captured["json"]["tools"] == [{"type": "web_search"}]


def test_empty_native_tools_raises_before_call(monkeypatch):
    # A model that yields no native tools must fail honestly pre-call (no toolless
    # request -> no ungrounded-answer silent dud).
    monkeypatch.setattr(rds, "_native_search_tools", lambda m, p: [])
    with pytest.raises(WebSearchProviderError):
        rds.responses_delegate_search("q", _ctx("grok-4-1-fast-reasoning"))


from server.engine_rebuild.tools.web_search_result import WebSearchSource

def _responses_body(answer_text, citations):
    # Mirrors the sealed Responses message-item shape (output_text parts +
    # url_citation annotations).
    return {
        "output": [
            {"type": "web_search_call", "status": "completed",
             "action": {"query": "q"}},
            {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": answer_text, "annotations": [
                    {"type": "url_citation", "url": c[0], "title": c[1]}
                    for c in citations
                ]},
            ]},
        ]
    }


def test_parse_answer_and_sources(capture, monkeypatch):
    body = _responses_body(
        "Tokyo is sunny, 21C.",
        [("https://example.com/wx", "Tokyo Weather")],
    )
    monkeypatch.setattr(
        rds, "_http_client_factory",
        lambda: _FakeClient(_FakeResp(json_body=body)),
    )
    result = rds.responses_delegate_search("weather", _ctx("gpt-5.1"))
    assert result.answer == "Tokyo is sunny, 21C."
    assert result.provider == Provider.OPENAI.value
    assert result.sources == [
        WebSearchSource(url="https://example.com/wx", title="Tokyo Weather", snippet="")
    ]


def test_parse_xai_numeric_title_falls_back_to_hostname(monkeypatch):
    # xAI populates citation title with a bare number; the reused
    # _project_citation_sources fallback must yield the hostname.
    body = _responses_body("ans", [("https://www.reuters.com/x", "1")])
    monkeypatch.setattr(
        rds, "_http_client_factory",
        lambda: _FakeClient(_FakeResp(json_body=body)),
    )
    result = rds.responses_delegate_search("q", _ctx("grok-4-1-fast-reasoning"))
    assert result.sources[0].title == "reuters.com"
    assert result.sources[0].snippet == ""  # Responses annotations carry no snippet


def test_non_2xx_logs_body_and_raises(monkeypatch, caplog):
    monkeypatch.setattr(
        rds, "_http_client_factory",
        lambda: _FakeClient(_FakeResp(status_code=401, text="bad key detail")),
    )
    with caplog.at_level("WARNING"):
        with pytest.raises(WebSearchProviderError):
            rds.responses_delegate_search("q", _ctx("gpt-5.1"))
    assert any("HTTP 401" in r.message for r in caplog.records)


import server.engine_rebuild.tools.delegate_search as ds
from server.engine_rebuild.tools.web_search_result import WebSearchResult as _WSR

def test_delegate_search_routes_responses_provider(monkeypatch):
    sentinel = _WSR(query="q", answer="ok", sources=[], provider="openai", model_id="gpt-5.1")
    called = {}
    def _fake(query, ctx):
        called.update(query=query, model=ctx.model)
        return sentinel
    monkeypatch.setattr(ds, "responses_delegate_search", _fake, raising=False)
    out = ds.delegate_search("find news", _ctx("gpt-5.1"))
    assert out is sentinel
    assert called == {"query": "find news", "model": "gpt-5.1"}

"""
search_web tool: free external search with source URLs and fallbacks.

All HTTP is served by httpx.MockTransport; nothing leaves the machine.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import httpx
import pytest

import app.ai.tools_research as research
from app.ai.tools import get_schema


def _wiki(*titles, snippet="<span class=\"searchmatch\">Dubai</span> &amp; more"):
    return {"query": {"search": [{"title": t, "snippet": snippet} for t in titles]}}


@pytest.fixture
def served(monkeypatch):
    """Install a MockTransport; returns the list of requests it saw."""
    seen: list[httpx.Request] = []
    routes: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply = routes.get(request.url.host)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(request)
        status, body = reply if reply else (404, {})
        return httpx.Response(status, json=body)

    monkeypatch.setattr(research, "_transport", httpx.MockTransport(handler))
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    return seen, routes


def test_tool_is_registered_for_the_builtin_agents():
    schema = get_schema("search_web")
    assert schema is not None and schema.parameters["required"] == ["query"]


async def test_english_query_uses_english_wikipedia_with_urls(served):
    seen, routes = served
    routes["en.wikipedia.org"] = (200, _wiki("Dubai Mall"))
    out = await research.search_web("dubai mall")
    assert out["provider"] == "wikipedia"
    assert out["results"] == [{"title": "Dubai Mall", "url": "https://en.wikipedia.org/wiki/Dubai_Mall",
                               "snippet": "Dubai & more", "source": "wikipedia-en"}]
    assert seen[0].url.params["srsearch"] == "dubai mall"


async def test_arabic_query_uses_arabic_wikipedia(served):
    seen, routes = served
    routes["ar.wikipedia.org"] = (200, _wiki("برج خليفة"))
    out = await research.search_web("برج خليفة")
    assert seen[0].url.host == "ar.wikipedia.org"
    assert out["results"][0]["url"] == "https://ar.wikipedia.org/wiki/برج_خليفة"


async def test_arabic_with_no_results_falls_back_to_english(served):
    seen, routes = served
    routes["ar.wikipedia.org"] = (200, {"query": {"search": []}})
    routes["en.wikipedia.org"] = (200, _wiki("Al Khawaneej"))
    out = await research.search_web("الخوانيج")
    assert [r.url.host for r in seen] == ["ar.wikipedia.org", "en.wikipedia.org"]
    assert out["results"][0]["source"] == "wikipedia-en"


async def test_brave_is_used_when_key_is_set(served, monkeypatch):
    seen, routes = served
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    routes["api.search.brave.com"] = (200, {"web": {"results": [
        {"title": "<b>Flow</b>", "url": "https://example.com/flow", "description": "AI studio"},
        {"title": "insecure", "url": "http://example.com/x", "description": "dropped"},
    ]}})
    out = await research.search_web("flow automation")
    assert out["provider"] == "brave"
    assert out["results"] == [{"title": "Flow", "url": "https://example.com/flow",
                               "snippet": "AI studio", "source": "brave"}]
    assert seen[0].headers["X-Subscription-Token"] == "test-key"


async def test_brave_failure_recovers_with_wikipedia(served, monkeypatch):
    seen, routes = served
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    routes["api.search.brave.com"] = (429, {})
    routes["en.wikipedia.org"] = (200, _wiki("Automation"))
    out = await research.search_web("automation")
    assert out["provider"] == "wikipedia" and out["results"]
    assert "Brave search failed; used Wikipedia instead" in out["notes"]


async def test_unreachable_sources_return_an_error_not_an_exception(served):
    _, routes = served
    routes["en.wikipedia.org"] = httpx.ConnectError("down")
    out = await research.search_web("anything")
    assert out["results"] == [] and "unreachable" in out["error"]


async def test_bad_json_is_handled(served):
    _, routes = served
    routes["en.wikipedia.org"] = lambda req: httpx.Response(200, content=b"not json")
    out = await research.search_web("anything")
    assert out["results"] == [] and "error" in out


async def test_empty_query_makes_no_request(served):
    seen, _ = served
    out = await research.search_web("   ")
    assert out == {"error": "Empty query", "results": []} and seen == []


async def test_limits_and_long_queries_are_capped(served):
    seen, routes = served
    routes["en.wikipedia.org"] = (200, _wiki(*[f"T{i}" for i in range(9)]))
    out = await research.search_web("x " * 400, max_results=50)
    assert len(out["results"]) == 5
    assert seen[0].url.params["srlimit"] == "5"
    assert len(seen[0].url.params["srsearch"]) <= 300


async def test_no_results_tells_the_agent_to_rephrase(served):
    _, routes = served
    routes["en.wikipedia.org"] = (200, {"query": {"search": []}})
    out = await research.search_web("zzqqxx")
    assert out["results"] == [] and "No results; try other words" in out["notes"]


async def test_only_fixed_hosts_are_contacted(served, monkeypatch):
    seen, routes = served
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "k")
    routes["api.search.brave.com"] = (200, {"web": {"results": []}})
    routes["en.wikipedia.org"] = (200, _wiki("A"))
    await research.search_web("http://169.254.169.254/latest/meta-data")
    assert {r.url.host for r in seen} <= {"api.search.brave.com", "en.wikipedia.org", "ar.wikipedia.org"}


async def test_runs_through_the_tool_executor(served):
    from app.core.ai.tools.executor import ToolExecutor
    _, routes = served
    routes["en.wikipedia.org"] = (200, _wiki("Flow"))
    result = await ToolExecutor().execute("search_web", {"query": "flow"}, allowed_tools={"search_web"})
    assert result.success and "https://en.wikipedia.org/wiki/Flow" in result.output

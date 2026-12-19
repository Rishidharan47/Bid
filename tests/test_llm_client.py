"""Exercise the real Anthropic SDK request/response path against a mocked HTTP transport:
checks the request the tool sends and how streamed responses are handled."""

import json

import anthropic
import httpx2
import pytest

from tender_extract import prompts
from tender_extract.llm import ClaudeJSON, LLMError, OutputTruncated


def _sse(text: str, stop_reason: str = "end_turn") -> bytes:
    events = [
        ("message_start", {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1200, "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                 "delta": {"type": "signature_delta", "signature": "sig"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("content_block_start", {"type": "content_block_start", "index": 1,
                                 "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                 "delta": {"type": "text_delta", "text": text[: len(text) // 2]}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                 "delta": {"type": "text_delta", "text": text[len(text) // 2:]}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                           "usage": {"output_tokens": 300}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


def make(text: str, stop_reason: str = "end_turn", **kw):
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_sse(text, stop_reason))

    client = anthropic.Anthropic(api_key="test", max_retries=0,
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    return ClaudeJSON(client=client, **kw), seen


ITEM = {"requirement": "The bidder must hold ISO 9001.", "quote": "Bidders must hold ISO 9001.", "page": 3,
        "section": "3.3", "category": "certification", "kind": "requirement", "signal": "must",
        "basis": "must", "referenced_documents": []}


def test_request_shape_and_parse(tmp_path):
    llm, seen = make(json.dumps({"items": [ITEM]}), cache_dir=tmp_path)
    data = llm.call(prompts.EXTRACT_SYSTEM, "excerpt", prompts.EXTRACT_SCHEMA, "chunk 1.1")
    assert data == {"items": [ITEM]}
    req = seen[0]
    body = json.loads(req.content)
    assert req.url.path == "/v1/messages"
    assert body["model"] == "claude-opus-5-5" and body["stream"] is True
    assert body["max_tokens"] == 64000
    assert body["output_config"] == {"effort": "high",
                                     "format": {"type": "json_schema", "schema": prompts.EXTRACT_SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in req.headers["anthropic-beta"]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in body and "temperature" not in body
    assert llm.usage.input_tokens == 1200 and llm.usage.output_tokens == 300

    # second identical call is served from the on-disk cache
    assert llm.call(prompts.EXTRACT_SYSTEM, "excerpt", prompts.EXTRACT_SCHEMA, "chunk 1.1") == data
    assert len(seen) == 1 and llm.usage.cached_calls == 1


def test_no_fallbacks_uses_plain_endpoint():
    llm, seen = make(json.dumps({"items": []}), use_fallbacks=False)
    llm.call("sys", "u", prompts.EXTRACT_SCHEMA, "x")
    body = json.loads(seen[0].content)
    assert "fallbacks" not in body and "server-side-fallback" not in seen[0].headers.get("anthropic-beta", "")


def test_max_tokens_raises_truncated():
    llm, _ = make('{"items": [', stop_reason="max_tokens")
    with pytest.raises(OutputTruncated):
        llm.call("sys", "u", prompts.EXTRACT_SCHEMA, "x")


def test_refusal_raises():
    llm, _ = make("", stop_reason="refusal")
    with pytest.raises(LLMError, match="declined"):
        llm.call("sys", "u", prompts.EXTRACT_SCHEMA, "x")


def test_api_error_raises():
    def handler(request):
        return httpx2.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "x"}})
    client = anthropic.Anthropic(api_key="t", max_retries=0,
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    with pytest.raises(LLMError, match="API error"):
        ClaudeJSON(client=client).call("sys", "u", prompts.EXTRACT_SCHEMA, "x")

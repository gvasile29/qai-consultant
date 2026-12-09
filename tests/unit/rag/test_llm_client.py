"""
Tests for LLMClient in src/qai_consultant/rag/agent.py.

All tests use unittest.mock — no real Mistral or OpenRouter API calls are made.

Covers:
1.  _chat_once returns Mistral response when Mistral succeeds
2.  _chat_once falls back to OpenRouter when Mistral raises an exception
3.  _chat_once raises QAIConnectionError when both providers fail
4.  _chat_stream yields chunks from Mistral when Mistral succeeds
5.  _chat_stream falls back to OpenRouter when Mistral streaming fails
6.  _chat_stream raises QAIConnectionError when both providers fail
7.  chat(stream=False) calls _chat_once and not _chat_stream
8.  chat(stream=True) returns a generator via _chat_stream
"""

import sys
import os
import pytest
os.environ["ANONYMIZED_TELEMETRY"] = "False"

from pathlib import Path
from unittest.mock import patch, MagicMock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
SRC_DIR = REPO_ROOT / "src"

from qai_consultant.rag.agent import LLMClient, QAIConnectionError


# ── Helpers ─────────────────────────────────────────────────────────────────────

def _make_client() -> LLMClient:
    """Instantiate LLMClient with fake keys (constructors are key-only, no network)."""
    return LLMClient(mistral_api_key="mk-test", openrouter_api_key="or-test")


def _make_mistral_response(text: str) -> MagicMock:
    """Fake Mistral SDK non-streaming response (choices[0].message.content)."""
    choice = MagicMock()
    choice.message.content = text
    response = MagicMock()
    response.choices = [choice]
    return response


def _make_openrouter_response(text: str) -> MagicMock:
    """Fake OpenAI-compatible (OpenRouter) non-streaming response (choices[0].message.content)."""
    choice = MagicMock()
    choice.message.content = text
    response = MagicMock()
    response.choices = [choice]
    return response


def _make_mistral_stream_events(chunks: list):
    """
    Fake Mistral SDK streaming events.
    Each event exposes event.data.choices[0].delta.content.
    """
    events = []
    for text in chunks:
        delta = MagicMock()
        delta.content = text
        choice = MagicMock()
        choice.delta = delta
        event = MagicMock()
        event.data.choices = [choice]
        events.append(event)
    return iter(events)


def _make_openrouter_stream_chunks(chunks: list):
    """
    Fake OpenAI-compatible (OpenRouter) streaming chunks.
    Each chunk exposes chunk.choices[0].delta.content.
    """
    items = []
    for text in chunks:
        delta = MagicMock()
        delta.content = text
        choice = MagicMock()
        choice.delta = delta
        chunk_mock = MagicMock()
        chunk_mock.choices = [choice]
        items.append(chunk_mock)
    return iter(items)


# ── Tests ───────────────────────────────────────────────────────────────────────

def test_mistral_primary_returns_response():
    """_chat_once returns Mistral response when Mistral succeeds."""
    client = _make_client()
    messages = [{"role": "user", "content": "generate a strategy"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.return_value = _make_mistral_response("Mistral generated this.")
        result = client._chat_once(messages)

    assert result == "Mistral generated this."
    mock_mistral_chat.complete.assert_called_once()
    mock_or_create.assert_not_called()


def test_openrouter_fallback_on_mistral_failure():
    """_chat_once falls back to OpenRouter when Mistral raises an exception."""
    client = _make_client()
    messages = [{"role": "user", "content": "generate a strategy"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.side_effect = Exception("Mistral API unavailable")
        mock_or_create.return_value = _make_openrouter_response("OpenRouter fallback response.")
        result = client._chat_once(messages)

    assert result == "OpenRouter fallback response."
    mock_mistral_chat.complete.assert_called_once()
    mock_or_create.assert_called_once()


def test_both_fail_raises_connection_error():
    """_chat_once raises QAIConnectionError when both Mistral and OpenRouter fail."""
    client = _make_client()
    messages = [{"role": "user", "content": "generate a strategy"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.side_effect = Exception("Mistral down")
        mock_or_create.side_effect = Exception("OpenRouter down")

        with pytest.raises(QAIConnectionError) as exc_info:
            client._chat_once(messages)

    error_msg = str(exc_info.value)
    assert "LLM generation failed" in error_msg or "OpenRouter" in error_msg


def test_streaming_mistral_primary():
    """_chat_stream yields chunks from Mistral when Mistral streaming succeeds."""
    client = _make_client()
    messages = [{"role": "user", "content": "stream test"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.return_value = _make_mistral_stream_events(
            ["Risk ", "Register ", "generated."]
        )
        result = list(client._chat_stream(messages))

    assert result == ["Risk ", "Register ", "generated."]
    mock_mistral_chat.stream.assert_called_once()
    mock_or_create.assert_not_called()


def test_streaming_openrouter_fallback():
    """_chat_stream falls back to OpenRouter when Mistral streaming raises an exception."""
    client = _make_client()
    messages = [{"role": "user", "content": "stream test"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.side_effect = Exception("Mistral streaming unavailable")
        mock_or_create.return_value = _make_openrouter_stream_chunks(["Fallback ", "chunks."])
        result = list(client._chat_stream(messages))

    assert result == ["Fallback ", "chunks."]
    mock_mistral_chat.stream.assert_called_once()
    mock_or_create.assert_called_once()


def test_streaming_both_fail_raises_connection_error():
    """_chat_stream raises QAIConnectionError when both providers fail during streaming."""
    client = _make_client()
    messages = [{"role": "user", "content": "stream test"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.side_effect = Exception("Mistral streaming down")
        mock_or_create.side_effect = Exception("OpenRouter streaming down")

        with pytest.raises(QAIConnectionError) as exc_info:
            list(client._chat_stream(messages))

    error_msg = str(exc_info.value)
    assert "LLM streaming failed" in error_msg or "OpenRouter" in error_msg


def test_openrouter_calls_send_the_free_model_fallback_chain():
    """Both OpenRouter paths send OpenRouter's `models` fallback array so a
    rate-limited/removed free model falls through to the next one."""
    from qai_consultant.rag import agent

    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.side_effect = Exception("down")
        mock_mistral_chat.stream.side_effect = Exception("down")
        mock_or_create.side_effect = [
            _make_openrouter_response("ok"),
            _make_openrouter_stream_chunks(["ok"]),
        ]
        client._chat_once(messages)
        list(client._chat_stream(messages))

    for call in mock_or_create.call_args_list:
        assert call.kwargs["model"] == agent.OPENROUTER_MODELS[0]
        assert call.kwargs["extra_body"] == {"models": agent.OPENROUTER_MODELS}


def test_openrouter_stream_skips_chunks_without_choices():
    """OpenRouter can send keep-alive/usage chunks with an empty `choices`
    list; indexing choices[0] on them must not abort the stream."""
    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    empty = MagicMock()
    empty.choices = []
    real = list(_make_openrouter_stream_chunks(["A", "B"]))

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.side_effect = Exception("down")
        mock_or_create.return_value = iter([empty, real[0], empty, real[1]])
        result = list(client._chat_stream(messages))

    assert result == ["A", "B"]


def test_empty_mistral_stream_falls_back_to_openrouter():
    """A Mistral stream that ends normally with no content is a failure, not
    a valid empty document — and nothing reached the consumer, so falling
    back is safe."""
    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.return_value = _make_mistral_stream_events(["", ""])
        mock_or_create.return_value = _make_openrouter_stream_chunks(["Fallback."])
        assert list(client._chat_stream(messages)) == ["Fallback."]
    mock_or_create.assert_called_once()


def test_empty_openrouter_stream_raises_instead_of_returning_nothing():
    """Observed live: a free model spent its whole token budget on hidden
    reasoning and streamed no content, which the app silently stored as an
    empty (failed) Risk Register with no message."""
    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.side_effect = Exception("down")
        mock_or_create.return_value = _make_openrouter_stream_chunks(["", ""])
        with pytest.raises(QAIConnectionError) as exc_info:
            list(client._chat_stream(messages))
    assert "empty response" in str(exc_info.value)


def test_empty_responses_on_the_non_streaming_path():
    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.return_value = _make_mistral_response("")
        mock_or_create.return_value = _make_openrouter_response("From OpenRouter.")
        assert client._chat_once(messages) == "From OpenRouter."

        mock_or_create.return_value = _make_openrouter_response(None)
        with pytest.raises(QAIConnectionError) as exc_info:
            client._chat_once(messages)
    assert "empty response" in str(exc_info.value)


def test_openrouter_error_payload_without_choices_surfaces_provider_error():
    """Observed live: OpenRouter returned a body with `choices: null` and an
    `error` object, which surfaced as "'NoneType' object is not subscriptable"."""
    client = _make_client()
    messages = [{"role": "user", "content": "x"}]
    error_response = MagicMock()
    error_response.choices = None
    error_response.model_extra = {"error": {"message": "Upstream error from Nvidia: overloaded"}}

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.complete.side_effect = Exception("down")
        mock_or_create.return_value = error_response
        with pytest.raises(QAIConnectionError) as exc_info:
            client._chat_once(messages)

    message = str(exc_info.value)
    assert "Upstream error from Nvidia: overloaded" in message
    assert "NoneType" not in message
    # Hosted app: end users can't act on API keys — that hint belongs in the log.
    assert "API key" not in message and "secrets" not in message


def test_openrouter_fallback_chain_uses_only_free_models():
    """The fallback runs on OpenRouter's free tier — a paid model in the chain
    would silently accrue charges on an account with no credits. Auto-routers
    ("openrouter/free", "openrouter/auto") are banned: live, one routed the
    Risk Register to a content-safety classifier that returned "User Safety: safe"."""
    from qai_consultant.rag import agent

    assert 1 <= len(agent.OPENROUTER_MODELS) <= 3
    for model in agent.OPENROUTER_MODELS:
        assert model.endswith(":free"), model
        assert not model.startswith("openrouter/"), model


def _failing_after(events, exc):
    """Yield the given stream events, then raise exc — a mid-stream drop."""
    yield from events
    raise exc


def test_streaming_mid_stream_failure_does_not_restart_on_openrouter():
    """A Mistral failure AFTER content was yielded must not fall back: OpenRouter
    would restart the document from scratch and the consumer (st.write_stream,
    the saved file) would end up with the opening section duplicated."""
    client = _make_client()
    messages = [{"role": "user", "content": "stream test"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.return_value = _failing_after(
            _make_mistral_stream_events(["## Test Strategy\n", "partial "]),
            Exception("connection reset"),
        )
        received = []
        with pytest.raises(QAIConnectionError) as exc_info:
            for chunk in client._chat_stream(messages):
                received.append(chunk)

    assert received == ["## Test Strategy\n", "partial "]
    mock_or_create.assert_not_called()
    assert "interrupted" in str(exc_info.value)


def test_streaming_failure_before_first_token_still_falls_back():
    """A Mistral stream that dies before yielding any content is still safe to
    retry on OpenRouter — nothing has reached the consumer yet."""
    client = _make_client()
    messages = [{"role": "user", "content": "stream test"}]

    with patch.object(client._mistral, "chat") as mock_mistral_chat, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or_create:
        mock_mistral_chat.stream.return_value = _failing_after(
            _make_mistral_stream_events([""]), Exception("dropped before content")
        )
        mock_or_create.return_value = _make_openrouter_stream_chunks(["Fallback."])
        result = list(client._chat_stream(messages))

    assert result == ["Fallback."]
    mock_or_create.assert_called_once()


def test_chat_non_streaming_calls_chat_once():
    """chat(stream=False) delegates to _chat_once and does not call _chat_stream."""
    client = _make_client()
    messages = [{"role": "user", "content": "test"}]

    with patch.object(client, "_chat_once", return_value="once response") as mock_once, \
         patch.object(client, "_chat_stream") as mock_stream:
        result = client.chat(messages, stream=False)

    mock_once.assert_called_once_with(messages)
    mock_stream.assert_not_called()
    assert result == "once response"


def test_chat_streaming_calls_chat_stream():
    """chat(stream=True) delegates to _chat_stream and does not call _chat_once."""
    client = _make_client()
    messages = [{"role": "user", "content": "test"}]
    expected_chunks = ["chunk1", "chunk2", "chunk3"]

    with patch.object(client, "_chat_stream", return_value=iter(expected_chunks)) as mock_stream, \
         patch.object(client, "_chat_once") as mock_once:
        result = client.chat(messages, stream=True)

    mock_stream.assert_called_once_with(messages)
    mock_once.assert_not_called()
    assert list(result) == expected_chunks


# ── Manual runner ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    tests = [
        ("_chat_once returns Mistral response when Mistral succeeds", test_mistral_primary_returns_response),
        ("_chat_once falls back to OpenRouter on Mistral failure", test_openrouter_fallback_on_mistral_failure),
        ("_chat_once raises QAIConnectionError when both fail", test_both_fail_raises_connection_error),
        ("_chat_stream yields chunks from Mistral when Mistral succeeds", test_streaming_mistral_primary),
        ("_chat_stream falls back to OpenRouter when Mistral streaming fails", test_streaming_openrouter_fallback),
        ("_chat_stream raises QAIConnectionError when both streaming fail", test_streaming_both_fail_raises_connection_error),
        ("chat(stream=False) calls _chat_once", test_chat_non_streaming_calls_chat_once),
        ("chat(stream=True) returns generator via _chat_stream", test_chat_streaming_calls_chat_stream),
    ]
    passed = failed = 0
    for name, fn in tests:
        print(f"\n[TEST] {name}")
        try:
            fn()
            print("  PASS")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL: {e}")
            failed += 1
        except Exception as e:
            print(f"  ERROR: {type(e).__name__}: {e}")
            failed += 1
    print(f"\nResults: {passed} passed, {failed} failed")
    import sys as _sys
    _sys.exit(0 if failed == 0 else 1)


# ── Mistral 429 retry ───────────────────────────────────────────────────────────

class _RateLimited(Exception):
    status_code = 429


def test_mistral_429_is_retried_before_falling_back():
    """A transient 429 retries Mistral (after a wait) instead of dropping to OpenRouter."""
    client = _make_client()
    with patch.object(client._mistral, "chat") as mc, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or, \
         patch("qai_consultant.rag.agent.time.sleep") as sleep:
        mc.complete.side_effect = [_RateLimited("rate limited"), _make_mistral_response("ok")]
        assert client._chat_once([{"role": "user", "content": "x"}]) == "ok"
    assert mc.complete.call_count == 2
    sleep.assert_called_once_with(5)
    mock_or.assert_not_called()


def test_mistral_persistent_429_falls_back_after_retries():
    client = _make_client()
    with patch.object(client._mistral, "chat") as mc, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or, \
         patch("qai_consultant.rag.agent.time.sleep"):
        mc.complete.side_effect = _RateLimited("rate limited")
        mock_or.return_value = _make_openrouter_response("fallback")
        assert client._chat_once([{"role": "user", "content": "x"}]) == "fallback"
    assert mc.complete.call_count == 3


def test_non_429_error_is_not_retried():
    client = _make_client()
    with patch.object(client._mistral, "chat") as mc, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or, \
         patch("qai_consultant.rag.agent.time.sleep") as sleep:
        mc.complete.side_effect = Exception("boom")
        mock_or.return_value = _make_openrouter_response("fallback")
        client._chat_once([{"role": "user", "content": "x"}])
    assert mc.complete.call_count == 1
    sleep.assert_not_called()


def test_streaming_429_before_first_chunk_is_retried():
    client = _make_client()
    with patch.object(client._mistral, "chat") as mc, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or, \
         patch("qai_consultant.rag.agent.time.sleep"):
        mc.stream.side_effect = [_RateLimited("rate limited"), _make_mistral_stream_events(["a", "b"])]
        assert "".join(client._chat_stream([{"role": "user", "content": "x"}])) == "ab"
    assert mc.stream.call_count == 2
    mock_or.assert_not_called()


def test_429_text_in_message_without_status_is_not_retried():
    """Only the structured status code counts; message text must not trigger a retry."""
    client = _make_client()
    with patch.object(client._mistral, "chat") as mc, \
         patch.object(client._openrouter.chat.completions, "create") as mock_or, \
         patch("qai_consultant.rag.agent.time.sleep") as sleep:
        mc.complete.side_effect = Exception("API error occurred: Status 429 Body: x")
        mock_or.return_value = _make_openrouter_response("fallback")
        client._chat_once([{"role": "user", "content": "x"}])
    assert mc.complete.call_count == 1
    sleep.assert_not_called()

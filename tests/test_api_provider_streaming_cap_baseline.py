"""HttpProvider streaming byte cap is bypassed by an unterminated line (#216).

``_parse_streaming`` (``endpoint/providers.py:287-335``) advances ``total`` and
checks ``max_bytes`` only for lines *yielded* by ``resp.iter_lines()``.  httpx
0.28.1's ``LineDecoder.decode()`` deliberately buffers a chunk with no trailing
newline and returns ``[]``, so a trickled multi-MB line with no ``\\n`` never
reaches the cap check while the decoder buffer grows without bound.  The
non-streaming path ``_read_bounded_bytes`` (``:251-264``) counts every raw
chunk via ``iter_bytes()`` — the streaming path never calls it.

Observation smokes, no network: (1) the real httpx decoder shows the buffering
behavior; (2) drive the real ``_parse_streaming`` with a recording fake response
mimicking that decoder state and watch the cap never fire; (3) source
inspection pins the missing raw-byte check.  Current behavior is pinned as a
KNOWN BASELINE so a read-loop fix flips these assertions; controls prove a
terminated overlong line *is* rejected and a normal SSE stream still parses.
"""

from __future__ import annotations

import inspect
import json

import pytest
from httpx._decoders import LineDecoder

from endpoint.models import ProviderRecord
from endpoint.providers import HttpProvider

CAP = 64
UNTERMINATED = b"A" * (CAP * 4)


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


def _provider() -> HttpProvider:
    record = ProviderRecord(
        name="stream-cap-probe",
        base_url="https://api.legitimate-example.invalid",
        endpoint_path="v1/chat/completions",
        is_streaming=True,
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
    )
    return HttpProvider(record, log_service=_NullLog())


class _BufferedLineResp:
    """httpx state: no-newline chunk buffered, so iter_lines() yields nothing.

    ``iter_bytes()`` still holds the raw bytes — exactly what a bounded read
    loop would count. The recording flag shows whether the loop ever looks.
    """

    encoding = "utf-8"

    def __init__(self, raw: bytes = UNTERMINATED) -> None:
        self.raw = raw
        self.bytes_calls = 0

    def iter_lines(self):
        return iter(())

    def iter_bytes(self):
        self.bytes_calls += 1
        yield self.raw


class _LinesResp:
    encoding = "utf-8"

    def __init__(self, *lines: bytes) -> None:
        self.lines = lines

    def iter_lines(self):
        return iter(self.lines)

    def iter_bytes(self):
        # REGRESSION (#216): the bounded loop counts the raw byte stream, so
        # terminated lines arrive newline-delimited through iter_bytes().
        for line in self.lines:
            yield line + b"\n"


def test_httpx_decoder_buffers_unterminated_chunk_without_yielding() -> None:
    """Root cause (#216): a no-newline chunk is buffered, never yielded."""
    decoder = LineDecoder()
    assert decoder.decode("A" * 128) == []
    assert len("".join(decoder.buffer)) >= 128

    terminated = LineDecoder()
    assert terminated.decode("data: ok\n") == ["data: ok"]
    assert terminated.buffer == []


def test_unterminated_line_is_counted_and_capped() -> None:
    """REGRESSION (#216): 4x the cap over raw bytes raises, total counted."""
    resp = _BufferedLineResp()
    with pytest.raises(RuntimeError, match=r"bytes_read>64 limit=64"):
        _provider()._parse_streaming(resp, CAP)
    assert resp.bytes_calls == 1


def test_streaming_read_loop_checks_raw_bytes() -> None:
    """REGRESSION (#216): the streaming path now counts the raw byte stream."""
    stream_src = (
        inspect.getsource(HttpProvider._parse_streaming)
        + inspect.getsource(HttpProvider._parse_streaming_ex)
    )
    bounded_src = inspect.getsource(HttpProvider._read_bounded_bytes)
    assert "iter_bytes" in stream_src
    assert "resp.iter_lines()" not in stream_src
    assert "iter_bytes" in bounded_src


def test_control_terminated_overlong_line_is_rejected() -> None:
    """Control (#216): a yielded line over the cap still raises the guard."""
    with pytest.raises(RuntimeError, match=r"bytes_read>64 limit=64"):
        _provider()._parse_streaming(_LinesResp(b"x" * (CAP + 8)), CAP)


def test_control_normal_sse_stream_still_parses() -> None:
    """Control (#216): terminated SSE data / [DONE] handling is unchanged."""
    payload = {
        "choices": [{"message": {"content": "hel"}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 5},
    }
    line = b"data: " + json.dumps(payload).encode("utf-8")
    content, usage, total = _provider()._parse_streaming(
        _LinesResp(line, b"data: [DONE]"), 4096
    )
    assert content == "hel"
    assert usage == {"usage": {"prompt_tokens": 3, "completion_tokens": 5}}
    assert total > 0

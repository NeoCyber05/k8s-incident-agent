"""Real RTSP OPTIONS request/response latency measurement (Task 5).

This measures exactly one thing: the time for a complete RTSP ``OPTIONS``
request/response round trip, matched by ``CSeq``, with a bounded read and a
hard timeout. It deliberately does NOT measure:

* TCP connection setup time (excluded: the clock starts only after the
  socket is connected and the request is about to be sent).
* ffprobe's multi-second video-capture window (that measurement lives in
  ``rtsp_probe.py`` and is unrelated/unchanged by this module).

A camera that requires authentication gets at most one retry: the first
``OPTIONS`` is sent unauthenticated; if the response is ``401`` and a
credential is configured, exactly one authenticated retry (Basic or Digest,
whichever scheme the camera's challenge names) is sent with a fresh
``CSeq``. Only the *second* round trip is timed and reported -- the
auth-negotiation round trip is not included, so ``latency_seconds`` is
always a single authenticated request/response duration, never auth
negotiation plus retry combined. An unauthorized or otherwise non-200
observation is never reported as a usable latency: ``latency_seconds`` is
``None`` and ``status`` names why, so a broken/unauthenticated probe can
never be mistaken for "the camera answered fast".

No camera credential is ever placed in a URL, a log message, or a returned
field: this module sends Basic/Digest credentials only inside the
``Authorization`` request header, which is never echoed back in
``RtspLatencyResult`` or in any raised exception text. (Unlike
``rtsp_probe.py``'s ffprobe path, which must embed the credential in an
``rtsp://`` URL for ffmpeg and therefore needs ``redact()`` -- this module
has nothing to redact because the credential never appears in a string that
could be logged.)
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import hashlib
import re
import secrets
import time
from typing import Callable, Mapping

__all__ = ["RtspLatencyResult", "measure_rtsp_response"]

#: Cap on bytes read while waiting for a complete response header block
#: (terminated by a blank line). A camera/attacker that never sends a
#: terminator must not be allowed to grow this read unboundedly.
MAX_RESPONSE_HEADER_BYTES = 16 * 1024

_STATUS_LINE_RE = re.compile(r"^RTSP/\d\.\d\s+(\d{3})\s+.*$")
_DIGEST_PARAM_RE = re.compile(r'(\w+)=(?:"([^"]*)"|([^,\s]+))')


class _OversizedResponse(Exception):
    pass


class _MalformedResponse(Exception):
    pass


@dataclass(frozen=True)
class RtspLatencyResult:
    """Outcome of one RTSP OPTIONS latency measurement.

    ``status`` is one of ``"ok"``, ``"timeout"``, ``"connection_error"``,
    ``"unauthorized"``, or ``"protocol_error"``. ``latency_seconds`` is only
    ever non-``None`` when ``status == "ok"``: a timed-out, refused,
    unauthorized or malformed observation is never reported as a measured
    latency, and must never be treated as a valid peer measurement for
    outlier comparison.
    """

    status: str
    latency_seconds: float | None
    observed_at: float
    detail: str = ""


def _options_uri(host: str, port: int, path: str) -> str:
    """Bare (credential-free) RTSP URL for the OPTIONS request line.

    Never embeds a credential -- unlike ``rtsp_probe.rtsp_url`` (used for
    ffprobe, which needs it in the URL), this module authenticates only via
    the ``Authorization`` header, so there is nothing here to redact.
    """

    path = path if path.startswith("/") else f"/{path}"
    return f"rtsp://{host}:{int(port)}{path}"


def _build_request(uri: str, cseq: int, extra_headers: Mapping[str, str] | None = None) -> bytes:
    lines = [f"OPTIONS {uri} RTSP/1.0", f"CSeq: {cseq}", "User-Agent: aiops-its-gateway"]
    for key, value in (extra_headers or {}).items():
        lines.append(f"{key}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii", errors="ignore")


async def _read_headers(reader: asyncio.StreamReader, max_bytes: int) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = await reader.read(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > max_bytes:
            raise _OversizedResponse(f"response headers exceeded {max_bytes} byte cap")
    return buf


def _parse_response(buf: bytes, expected_cseq: int) -> tuple[int, dict[str, str]]:
    head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
    lines = head.split("\r\n")
    if not lines or not lines[0]:
        raise _MalformedResponse("empty or missing status line")
    match = _STATUS_LINE_RE.match(lines[0].strip())
    if not match:
        raise _MalformedResponse(f"malformed status line: {lines[0]!r}")
    status_code = int(match.group(1))

    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()

    reported_cseq = headers.get("cseq")
    if reported_cseq != str(expected_cseq):
        raise _MalformedResponse(f"CSeq mismatch: sent {expected_cseq}, got {reported_cseq!r}")

    return status_code, headers


def _build_authorization(challenge: str, credential: str, method: str, uri: str) -> str | None:
    """Build an ``Authorization`` header value for a Basic or Digest challenge.

    Returns ``None`` for any other/unparseable scheme -- the caller reports
    that as ``unauthorized`` rather than guessing at an unsupported scheme.
    """

    if not challenge:
        return None
    scheme, _, _rest = challenge.strip().partition(" ")
    scheme = scheme.lower()
    user, _, password = credential.partition(":")

    if scheme == "basic":
        token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        return f"Basic {token}"

    if scheme == "digest":
        params = {key: (quoted if quoted else bare) for key, quoted, bare in _DIGEST_PARAM_RE.findall(challenge)}
        realm = params.get("realm", "")
        nonce = params.get("nonce", "")
        qop = params.get("qop")
        ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        if qop:
            qop_value = qop.split(",")[0].strip()
            nc = "00000001"
            cnonce = secrets.token_hex(8)
            response = hashlib.md5(
                f"{ha1}:{nonce}:{nc}:{cnonce}:{qop_value}:{ha2}".encode()
            ).hexdigest()
            return (
                f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                f'response="{response}", qop={qop_value}, nc={nc}, cnonce="{cnonce}", algorithm=MD5'
            )
        response = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
        return f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{response}"'

    return None


async def _single_round_trip(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    uri: str,
    cseq: int,
    *,
    extra_headers: Mapping[str, str] | None,
    timeout_seconds: float,
    clock: Callable[[], float],
    max_header_bytes: int,
) -> tuple[float | None, int | None, dict[str, str], str]:
    """Send one OPTIONS request and time its matched response.

    Returns ``(elapsed_seconds_or_None, status_code_or_None, headers, status_name)``;
    ``status_name`` is ``"ok"`` only when a well-formed, CSeq-matched
    response was read before the timeout -- it is the caller's job to
    interpret the HTTP-like status code (200 vs. 401 vs. anything else).
    """

    start = clock()
    writer.write(_build_request(uri, cseq, extra_headers))
    await writer.drain()
    try:
        buf = await asyncio.wait_for(_read_headers(reader, max_header_bytes), timeout_seconds)
    except asyncio.TimeoutError:
        return None, None, {}, "timeout"
    except _OversizedResponse as exc:
        return None, None, {}, f"protocol_error:{exc}"
    end = clock()

    try:
        status_code, headers = _parse_response(buf, cseq)
    except _MalformedResponse as exc:
        return None, None, {}, f"protocol_error:{exc}"

    return end - start, status_code, headers, "ok"


async def measure_rtsp_response(
    host: str,
    port: int,
    path: str,
    credential: str | None = None,
    *,
    timeout_seconds: float = 3.0,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
    max_header_bytes: int = MAX_RESPONSE_HEADER_BYTES,
) -> RtspLatencyResult:
    """Measure one RTSP OPTIONS request/response round trip to ``host:port/path``.

    Connection setup is explicitly excluded from the measured latency: the
    clock starts only once the socket is connected and the request is about
    to be sent. If the first (unauthenticated) response is ``401`` and
    ``credential`` is set, exactly one authenticated retry is attempted
    (Basic or Digest, matching the camera's challenge); only that retry's
    own round trip is timed and reported as ``latency_seconds`` -- never the
    unauthenticated probe plus the retry combined.
    """

    observed_at = wall_clock()
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, int(port)), timeout_seconds)
    except asyncio.TimeoutError:
        return RtspLatencyResult("timeout", None, observed_at, "connection setup timed out")
    except OSError as exc:
        return RtspLatencyResult("connection_error", None, observed_at, f"connection failed: {exc.__class__.__name__}")

    try:
        uri = _options_uri(host, port, path)
        elapsed, status_code, headers, status_name = await _single_round_trip(
            reader, writer, uri, 1,
            extra_headers=None, timeout_seconds=timeout_seconds, clock=clock, max_header_bytes=max_header_bytes,
        )
        if status_name == "timeout":
            return RtspLatencyResult("timeout", None, observed_at, "no response to OPTIONS within timeout")
        if status_name.startswith("protocol_error"):
            return RtspLatencyResult("protocol_error", None, observed_at, status_name.split(":", 1)[1])

        if status_code == 200:
            return RtspLatencyResult("ok", elapsed, observed_at, "OPTIONS round trip")

        if status_code == 401:
            if not credential:
                return RtspLatencyResult(
                    "unauthorized", None, observed_at, "camera requires authentication; no credential configured"
                )
            auth_header = _build_authorization(headers.get("www-authenticate", ""), credential, "OPTIONS", uri)
            if auth_header is None:
                return RtspLatencyResult("unauthorized", None, observed_at, "unsupported authentication challenge")

            elapsed2, status_code2, _headers2, status_name2 = await _single_round_trip(
                reader, writer, uri, 2,
                extra_headers={"Authorization": auth_header},
                timeout_seconds=timeout_seconds, clock=clock, max_header_bytes=max_header_bytes,
            )
            if status_name2 == "timeout":
                return RtspLatencyResult("timeout", None, observed_at, "no response to authenticated retry within timeout")
            if status_name2.startswith("protocol_error"):
                return RtspLatencyResult("protocol_error", None, observed_at, status_name2.split(":", 1)[1])
            if status_code2 == 200:
                # Per-transaction timing: only this authenticated retry's own
                # round trip is reported, never auth negotiation + retry combined.
                return RtspLatencyResult("ok", elapsed2, observed_at, "authenticated OPTIONS round trip")
            if status_code2 == 401:
                return RtspLatencyResult("unauthorized", None, observed_at, "authentication rejected")
            return RtspLatencyResult(
                "protocol_error", None, observed_at, f"unexpected status {status_code2} on authenticated retry"
            )

        return RtspLatencyResult("protocol_error", None, observed_at, f"unexpected status {status_code}")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass

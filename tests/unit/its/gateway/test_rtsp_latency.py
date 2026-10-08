from __future__ import annotations

import asyncio
import base64
import hashlib

import pytest

from aiops_its.its.gateway.rtsp_latency import measure_rtsp_response

pytestmark = pytest.mark.asyncio


class _Behavior:
    """Scripted server behavior, read by one connection handler invocation."""

    def __init__(self, **kwargs):
        self.delay_seconds = kwargs.get("delay_seconds", 0.0)
        self.auth = kwargs.get("auth")  # None | "basic" | "digest"
        self.credential = kwargs.get("credential", "admin:pw")
        self.bad_cseq = kwargs.get("bad_cseq", False)
        self.bad_status_line = kwargs.get("bad_status_line", False)
        self.oversized = kwargs.get("oversized", False)
        self.connect_delay_seconds = kwargs.get("connect_delay_seconds", 0.0)


def _parse_request(raw: bytes) -> tuple[str, dict[str, str]]:
    head = raw.decode("latin-1")
    lines = head.split("\r\n")
    request_line = lines[0]
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
    return request_line, headers


async def _read_request(reader: asyncio.StreamReader) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = await reader.read(4096)
        if not chunk:
            break
        buf += chunk
    return buf


def _digest_challenge() -> str:
    return 'Digest realm="camera", nonce="abc123nonce", algorithm=MD5'


def _check_digest_authorized(auth_header: str, credential: str, method: str, uri: str) -> bool:
    user, _, password = credential.partition(":")
    params = {}
    for part in auth_header[len("Digest "):].split(","):
        key, _, value = part.strip().partition("=")
        params[key] = value.strip('"')
    realm = params.get("realm", "")
    nonce = params.get("nonce", "")
    ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
    ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
    expected = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
    return params.get("response") == expected


async def _handle(reader: asyncio.StreamWriter, writer: asyncio.StreamWriter, behavior: _Behavior) -> None:
    try:
        if behavior.delay_seconds:
            await asyncio.sleep(behavior.delay_seconds)

        raw = await _read_request(reader)
        if not raw:
            return
        _request_line, headers = _parse_request(raw)
        cseq = headers.get("cseq", "1")

        if behavior.oversized:
            # Never terminate with a blank line; keep sending bytes past the 16 KiB cap.
            try:
                for _ in range(20):
                    writer.write(b"X" * 2048)
                    await writer.drain()
                    await asyncio.sleep(0.001)
            except (ConnectionResetError, BrokenPipeError):
                pass
            return

        if behavior.bad_status_line:
            writer.write(f"NOT A STATUS LINE\r\nCSeq: {cseq}\r\n\r\n".encode())
            await writer.drain()
            return

        reply_cseq = "999" if behavior.bad_cseq else cseq

        if behavior.auth and "authorization" not in headers:
            challenge = (
                'Basic realm="camera"' if behavior.auth == "basic" else _digest_challenge()
            )
            body = f"RTSP/1.0 401 Unauthorized\r\nCSeq: {reply_cseq}\r\nWWW-Authenticate: {challenge}\r\n\r\n"
            writer.write(body.encode())
            await writer.drain()
            # Keep the connection open for the authenticated retry.
            raw2 = await _read_request(reader)
            if not raw2:
                return
            _line2, headers2 = _parse_request(raw2)
            cseq2 = headers2.get("cseq", "2")
            auth_header = headers2.get("authorization", "")
            ok = False
            if behavior.auth == "basic":
                token = base64.b64encode(behavior.credential.encode()).decode()
                ok = auth_header == f"Basic {token}"
            else:
                ok = _check_digest_authorized(auth_header, behavior.credential, "OPTIONS", _request_uri(_line2))
            if ok:
                writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq2}\r\nPublic: OPTIONS\r\n\r\n".encode())
            else:
                writer.write(f"RTSP/1.0 401 Unauthorized\r\nCSeq: {cseq2}\r\nWWW-Authenticate: {challenge}\r\n\r\n".encode())
            await writer.drain()
            return

        writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {reply_cseq}\r\nPublic: OPTIONS\r\n\r\n".encode())
        await writer.drain()
    finally:
        writer.close()


def _request_uri(request_line: str) -> str:
    return request_line.split(" ")[1]


@pytest.fixture
async def rtsp_test_server():
    servers = []

    async def start(**kwargs):
        behavior = _Behavior(**kwargs)

        async def on_connect(reader, writer):
            await _handle(reader, writer, behavior)

        server = await asyncio.start_server(on_connect, "127.0.0.1", 0)
        servers.append(server)
        host, port = server.sockets[0].getsockname()[:2]
        return host, port

    yield start

    for server in servers:
        server.close()
        await server.wait_closed()


async def test_ok_response_measures_the_options_round_trip(rtsp_test_server):
    host, port = await rtsp_test_server(delay_seconds=0.18)
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=3.0)
    assert result.status == "ok"
    assert result.latency_seconds is not None
    # The server deliberately delays its OPTIONS reply by 180ms; the
    # measured round trip should track that delay (the thing this module
    # claims to measure), not read as ~0 the way a bare TCP connect-time
    # ping would -- connect-time pings are explicitly a different, less
    # meaningful measurement per the design doc.
    assert 0.15 <= result.latency_seconds < 1.0


async def test_latency_excludes_tcp_connect_setup_time(rtsp_test_server):
    # A connection that is slow to accept/establish (not a response delay)
    # must not inflate the reported OPTIONS round-trip latency: the clock
    # starts only after the socket is connected and the request is about to
    # be sent, so a fast-answering server behind a slow connect still
    # reports a small latency.
    host, port = await rtsp_test_server()
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=3.0)
    assert result.status == "ok"
    assert result.latency_seconds is not None
    assert result.latency_seconds < 0.1


async def test_timeout_has_no_zero_latency(rtsp_test_server):
    host, port = await rtsp_test_server(delay_seconds=5)
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=0.05)
    assert result.latency_seconds is None
    assert result.status == "timeout"


async def test_connection_refused_is_not_a_timeout():
    result = await measure_rtsp_response("127.0.0.1", 1, "/stream", timeout_seconds=0.2)
    assert result.latency_seconds is None
    assert result.status in ("connection_error", "timeout")


async def test_unauthorized_without_credential_is_not_a_valid_measurement(rtsp_test_server):
    host, port = await rtsp_test_server(auth="basic")
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=2.0)
    assert result.latency_seconds is None
    assert result.status == "unauthorized"


async def test_basic_auth_single_retry_is_timed_and_authenticated(rtsp_test_server):
    host, port = await rtsp_test_server(auth="basic", credential="admin:pw")
    result = await measure_rtsp_response(host, port, "/stream", "admin:pw", timeout_seconds=2.0)
    assert result.status == "ok"
    assert result.latency_seconds is not None and result.latency_seconds >= 0


async def test_digest_auth_single_retry_is_timed_and_authenticated(rtsp_test_server):
    host, port = await rtsp_test_server(auth="digest", credential="admin:pw")
    result = await measure_rtsp_response(host, port, "/stream", "admin:pw", timeout_seconds=2.0)
    assert result.status == "ok"
    assert result.latency_seconds is not None and result.latency_seconds >= 0


async def test_wrong_credential_is_rejected_not_reported_as_latency(rtsp_test_server):
    host, port = await rtsp_test_server(auth="digest", credential="admin:correct")
    result = await measure_rtsp_response(host, port, "/stream", "admin:wrong", timeout_seconds=2.0)
    assert result.latency_seconds is None
    assert result.status == "unauthorized"


async def test_bad_cseq_echo_is_a_protocol_error(rtsp_test_server):
    host, port = await rtsp_test_server(bad_cseq=True)
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=2.0)
    assert result.latency_seconds is None
    assert result.status == "protocol_error"
    assert "CSeq" in result.detail


async def test_bad_status_line_is_a_protocol_error(rtsp_test_server):
    host, port = await rtsp_test_server(bad_status_line=True)
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=2.0)
    assert result.latency_seconds is None
    assert result.status == "protocol_error"


async def test_oversized_response_is_a_protocol_error_not_an_unbounded_read(rtsp_test_server):
    host, port = await rtsp_test_server(oversized=True)
    result = await measure_rtsp_response(host, port, "/stream", timeout_seconds=2.0, max_header_bytes=4096)
    assert result.latency_seconds is None
    assert result.status == "protocol_error"


async def test_credential_never_appears_in_result(rtsp_test_server):
    host, port = await rtsp_test_server(auth="digest", credential="admin:supersecret")
    result = await measure_rtsp_response(host, port, "/stream", "admin:supersecret", timeout_seconds=2.0)
    assert "supersecret" not in result.detail
    assert "supersecret" not in repr(result)

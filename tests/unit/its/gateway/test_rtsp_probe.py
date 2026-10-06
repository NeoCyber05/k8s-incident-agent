from __future__ import annotations

import json

from aiops_its.its.gateway.rtsp_latency import RtspLatencyResult
from aiops_its.its.gateway.rtsp_probe import RtspProber, parse_ffprobe, redact, rtsp_url

FFPROBE_OK = {
    "streams": [{"index": 0, "codec_type": "video", "avg_frame_rate": "15/1", "r_frame_rate": "15/1"}],
    "packets": [{"stream_index": 0, "size": 5000} for _ in range(40)],
}


def tcp_returning(stage):
    async def tcp(host, port, *, timeout_seconds):
        return stage

    return tcp


def runner_returning(code, stdout="", stderr=""):
    calls = []

    def runner(command, timeout):
        calls.append(command)
        return code, stdout, stderr

    runner.calls = calls
    return runner


def latency_returning(result: RtspLatencyResult):
    calls = []

    async def latency_prober(host, port, path, credential=None, *, timeout_seconds=2.0):
        calls.append((host, port, path, credential))
        return result

    latency_prober.calls = calls
    return latency_prober


# Real-network latency measurement is Task 5's own concern (test_rtsp_latency.py
# tests it against a real asyncio TCP server); every test here that reaches
# RtspProber.probe() stubs it out so these tests never make a real connection.
_NO_LATENCY = latency_returning(RtspLatencyResult("protocol_error", None, 0.0, "stubbed"))


def test_parse_measures_bitrate_fps_and_drop():
    result = parse_ffprobe(FFPROBE_OK, 3.0)
    assert result.stage == "ok" and result.frames == 40
    assert result.bitrate_kbps == round(40 * 5000 * 8 / 1000 / 3, 1)
    assert result.fps == round(40 / 3, 2)
    assert result.frame_drop_ratio == round(1 - 40 / 45, 4)


def test_parse_without_packets_is_no_frames():
    assert parse_ffprobe({"streams": FFPROBE_OK["streams"], "packets": []}, 3.0).stage == "no_frames"


def test_url_quotes_credentials_and_redaction_hides_them():
    url = rtsp_url("192.168.0.101", 554, "stream2", "admin:p@ss:word")
    assert url == "rtsp://admin:p%40ss%3Aword@192.168.0.101:554/stream2"
    assert redact(f"Connection to {url} failed") == "Connection to rtsp://***@192.168.0.101:554/stream2 failed"


async def test_tcp_failure_skips_ffprobe():
    runner = runner_returning(0, json.dumps(FFPROBE_OK))
    prober = RtspProber(runner=runner, tcp=tcp_returning("tcp_refused"))
    result = await prober.probe("10.0.0.2", 8554, "/mjpeg/1")
    assert result.stage == "tcp_refused" and not result.up
    assert runner.calls == []


async def test_ffprobe_error_is_rtsp_error_without_secrets():
    runner = runner_returning(1, stderr="rtsp://admin:secret@10.0.0.1:554/stream2: 401 Unauthorized")
    prober = RtspProber(runner=runner, tcp=tcp_returning("ok"), latency_prober=_NO_LATENCY)
    result = await prober.probe("10.0.0.1", 554, "/stream2", "admin:secret")
    assert result.stage == "rtsp_error"
    assert "secret" not in result.detail and "401" in result.detail
    assert runner.calls[0][-1] == "rtsp://admin:secret@10.0.0.1:554/stream2"
    assert "-rtsp_transport" in runner.calls[0]


async def test_ffprobe_success_reports_up():
    prober = RtspProber(
        runner=runner_returning(0, json.dumps(FFPROBE_OK)), tcp=tcp_returning("ok"), latency_prober=_NO_LATENCY
    )
    result = await prober.probe("10.0.0.1", 554, "/stream2")
    assert result.up and result.fps == round(40 / 3, 2)


async def test_latency_is_measured_and_attached_to_the_probe_result():
    latency_prober = latency_returning(RtspLatencyResult("ok", 0.123, 1_700_000_000.0, "OPTIONS round trip"))
    prober = RtspProber(
        runner=runner_returning(0, json.dumps(FFPROBE_OK)), tcp=tcp_returning("ok"), latency_prober=latency_prober
    )
    result = await prober.probe("10.0.0.1", 554, "/stream2", "admin:pw")
    assert result.up
    assert result.rtsp_response_latency_seconds == 0.123
    assert result.rtsp_latency_observed_at == 1_700_000_000.0
    assert latency_prober.calls == [("10.0.0.1", 554, "/stream2", "admin:pw")]


async def test_latency_probe_failure_does_not_flip_an_otherwise_healthy_stream():
    prober = RtspProber(
        runner=runner_returning(0, json.dumps(FFPROBE_OK)), tcp=tcp_returning("ok"), latency_prober=_NO_LATENCY
    )
    result = await prober.probe("10.0.0.1", 554, "/stream2")
    assert result.up and result.stage == "ok"
    assert result.rtsp_response_latency_seconds is None
    assert result.rtsp_latency_observed_at is None


async def test_latency_probe_exception_is_isolated_from_the_stream_probe():
    async def exploding_latency(host, port, path, credential=None, *, timeout_seconds=2.0):
        raise RuntimeError("boom")

    prober = RtspProber(
        runner=runner_returning(0, json.dumps(FFPROBE_OK)), tcp=tcp_returning("ok"), latency_prober=exploding_latency
    )
    result = await prober.probe("10.0.0.1", 554, "/stream2")
    assert result.up  # ffprobe success is untouched by the latency probe raising
    assert result.rtsp_response_latency_seconds is None


async def test_tcp_down_skips_latency_probe_too():
    latency_prober = latency_returning(RtspLatencyResult("ok", 0.05, 1.0))
    prober = RtspProber(runner=runner_returning(0), tcp=tcp_returning("tcp_timeout"), latency_prober=latency_prober)
    result = await prober.probe("10.0.0.2", 554, "/stream2")
    assert result.stage == "tcp_timeout"
    assert result.rtsp_response_latency_seconds is None
    assert latency_prober.calls == []

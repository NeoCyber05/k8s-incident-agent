from __future__ import annotations

import json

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
    prober = RtspProber(runner=runner, tcp=tcp_returning("ok"))
    result = await prober.probe("10.0.0.1", 554, "/stream2", "admin:secret")
    assert result.stage == "rtsp_error"
    assert "secret" not in result.detail and "401" in result.detail
    assert runner.calls[0][-1] == "rtsp://admin:secret@10.0.0.1:554/stream2"
    assert "-rtsp_transport" in runner.calls[0]


async def test_ffprobe_success_reports_up():
    prober = RtspProber(runner=runner_returning(0, json.dumps(FFPROBE_OK)), tcp=tcp_returning("ok"))
    result = await prober.probe("10.0.0.1", 554, "/stream2")
    assert result.up and result.fps == round(40 / 3, 2)

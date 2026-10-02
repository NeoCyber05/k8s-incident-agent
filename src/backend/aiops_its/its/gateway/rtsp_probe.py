"""Black-box probes for real field devices: TCP connect and RTSP via ffprobe.

A camera probe runs in two stages so RCA can tell failure modes apart:

* ``tcp_timeout``  – nothing answers (no power, cable, wrong network)
* ``tcp_refused``  – host is alive but the RTSP port is closed (firmware hung)
* ``rtsp_error``   – port open but the RTSP session fails
* ``no_frames``    – session opens but no video arrives
* ``ok``           – frames received; bitrate/FPS/drop measured over the window

ffprobe runs in a worker thread (not ``create_subprocess_exec``) so the
gateway also works on a Windows selector event loop, which aiomqtt needs.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import re
import subprocess
from typing import Any, Callable, Literal
from urllib.parse import quote

ProbeStage = Literal["tcp_refused", "tcp_timeout", "rtsp_error", "no_frames", "ok"]
TcpStage = Literal["ok", "tcp_refused", "tcp_timeout"]

# (command, timeout_seconds) -> (returncode, stdout, stderr)
CommandRunner = Callable[[list[str], float], tuple[int, str, str]]

_CREDENTIAL_RE = re.compile(r"(rtsp://)[^/@\s]+@")


@dataclass(frozen=True)
class ProbeResult:
    stage: ProbeStage
    bitrate_kbps: float | None = None
    fps: float | None = None
    frame_drop_ratio: float | None = None
    frames: int = 0
    detail: str = ""

    @property
    def up(self) -> bool:
        return self.stage == "ok"


async def tcp_probe(host: str, port: int, *, timeout_seconds: float = 1.0) -> TcpStage:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, int(port)), timeout_seconds)
    except asyncio.TimeoutError:
        return "tcp_timeout"
    except ConnectionRefusedError:
        return "tcp_refused"
    except OSError:
        # Unreachable network/host: indistinguishable from silence for an operator.
        return "tcp_timeout"
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return "ok"


def rtsp_url(host: str, port: int, path: str, credential: str | None = None) -> str:
    """RTSP URL for host:port/path; ``credential`` (``user:pass`` from the environment) becomes the URL userinfo."""
    auth = ""
    if credential:
        user, _, password = credential.partition(":")
        auth = f"{quote(user, safe='')}:{quote(password, safe='')}@"
    path = path if path.startswith("/") else f"/{path}"
    return f"rtsp://{auth}{host}:{int(port)}{path}"


def redact(text: str) -> str:
    return _CREDENTIAL_RE.sub(r"\1***@", text)


def _rate(value: Any) -> float:
    try:
        num, _, den = str(value).partition("/")
        return float(num) / float(den or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def parse_ffprobe(body: dict[str, Any], window_seconds: float) -> ProbeResult:
    streams = [item for item in body.get("streams") or [] if item.get("codec_type", "video") == "video"]
    video_index = streams[0].get("index", 0) if streams else 0
    packets = [item for item in body.get("packets") or [] if item.get("stream_index", video_index) == video_index]
    if not packets:
        return ProbeResult(stage="no_frames", detail="stream opened but no video packets arrived")
    frames = len(packets)
    size = sum(int(item.get("size") or 0) for item in packets)
    expected = 0.0
    if streams:
        expected = _rate(streams[0].get("avg_frame_rate")) or _rate(streams[0].get("r_frame_rate"))
    drop = max(0.0, 1.0 - frames / (expected * window_seconds)) if expected > 0 else 0.0
    return ProbeResult(
        stage="ok",
        bitrate_kbps=round(size * 8 / 1000 / window_seconds, 1),
        fps=round(frames / window_seconds, 2),
        frame_drop_ratio=round(min(1.0, drop), 4),
        frames=frames,
    )


def _run_command(command: list[str], timeout_seconds: float) -> tuple[int, str, str]:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds, check=False)
    except subprocess.TimeoutExpired:
        return 124, "", "ffprobe timed out"
    except FileNotFoundError:
        return 127, "", "ffprobe not installed"
    return completed.returncode, completed.stdout, completed.stderr


class RtspProber:
    def __init__(
        self,
        *,
        ffprobe: str = "ffprobe",
        window_seconds: float = 3.0,
        socket_timeout_seconds: float = 3.0,
        tcp_timeout_seconds: float = 1.0,
        max_concurrency: int = 4,
        runner: CommandRunner | None = None,
        tcp: Callable[..., Any] = tcp_probe,
    ) -> None:
        self.ffprobe = ffprobe
        self.window_seconds = window_seconds
        self.socket_timeout_seconds = socket_timeout_seconds
        self.tcp_timeout_seconds = tcp_timeout_seconds
        self.runner = runner or _run_command
        self.tcp = tcp
        self._semaphore = asyncio.Semaphore(max_concurrency)

    def command(self, url: str) -> list[str]:
        return [
            self.ffprobe,
            "-v", "error",
            "-rtsp_transport", "tcp",
            "-timeout", str(int(self.socket_timeout_seconds * 1_000_000)),
            "-read_intervals", f"%+{self.window_seconds:g}",
            "-select_streams", "v:0",
            "-show_entries", "packet=size,stream_index:stream=index,codec_type,avg_frame_rate,r_frame_rate",
            "-of", "json",
            url,
        ]

    async def probe(self, host: str, port: int, path: str, credential: str | None = None) -> ProbeResult:
        stage = await self.tcp(host, port, timeout_seconds=self.tcp_timeout_seconds)
        if stage != "ok":
            return ProbeResult(stage=stage, detail=f"{host}:{port} {stage}")
        command = self.command(rtsp_url(host, port, path, credential))
        timeout = self.window_seconds + self.socket_timeout_seconds + 2.0
        async with self._semaphore:
            code, stdout, stderr = await asyncio.to_thread(self.runner, command, timeout)
        if code != 0:
            message = redact((stderr or "").strip().splitlines()[-1] if (stderr or "").strip() else f"exit {code}")
            return ProbeResult(stage="rtsp_error", detail=message[:200])
        try:
            body = json.loads(stdout or "{}")
        except ValueError:
            return ProbeResult(stage="rtsp_error", detail="unparseable ffprobe output")
        return parse_ffprobe(body, self.window_seconds)

"""ffmpeg / ffprobe wrapper. Every audio/video operation in the app goes through here."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


class MediaError(RuntimeError):
    pass


class Media:
    def __init__(self, ffmpeg: str, ffprobe: str) -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe

    def _run(self, args: list[str]) -> str:
        proc = subprocess.run(args, capture_output=True, text=True)
        if proc.returncode != 0:
            raise MediaError(f"{Path(args[0]).name} failed:\n{proc.stderr[-2000:]}")
        return proc.stdout

    def version(self) -> str:
        return self._run([self.ffmpeg, "-version"]).splitlines()[0]

    def duration(self, path: Path, stream: str | None = None) -> float:
        """Container duration, or one stream's ('v:0' / 'a:0') duration."""
        args = [self.ffprobe, "-v", "error", "-of", "json"]
        if stream:
            args += ["-select_streams", stream, "-show_entries", "stream=duration"]
        else:
            args += ["-show_entries", "format=duration"]
        data = json.loads(self._run([*args, str(path)]))
        value = data["streams"][0]["duration"] if stream else data["format"]["duration"]
        return float(value)

    def has_audio(self, path: Path) -> bool:
        out = self._run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                str(path),
            ]
        )
        return bool(out.strip())

    def to_wav(self, src: Path, dest: Path) -> Path:
        """Normalise any audio (or a video's audio track) to 16-bit 48 kHz WAV."""
        self._run(
            [
                self.ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src),
                "-vn",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-c:a",
                "pcm_s16le",
                str(dest),
            ]
        )
        return dest

    def encode(
        self,
        frames_pattern: Path,
        fps: float,
        audio: Path,
        out: Path,
        *,
        crf: int,
        preset: str,
        out_fps: int,
        overlay_video: Path | None = None,
        pip_width: int = 480,
    ) -> Path:
        """Image sequence + audio (+ optional picture-in-picture video) -> H.264/AAC MP4."""
        args = [
            self.ffmpeg,
            "-y",
            "-v",
            "error",
            "-framerate",
            f"{fps}",
            "-i",
            str(frames_pattern),
            "-i",
            str(audio),
        ]
        if overlay_video:
            args += ["-i", str(overlay_video)]
            vf = (
                f"[2:v]scale={pip_width}:-2,format=yuv420p[pip];"
                f"[0:v][pip]overlay=W-w-{pip_width // 12}:H-h-{pip_width // 12}"
                ":eof_action=pass,format=yuv420p,tpad=stop_mode=clone:stop_duration=1[v]"
            )
            args += ["-filter_complex", vf, "-map", "[v]"]
        else:
            args += ["-map", "0:v", "-vf", "format=yuv420p,tpad=stop_mode=clone:stop_duration=1"]
        args += [
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-r",
            str(out_fps),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-shortest",
            str(out),
        ]
        self._run(args)
        return out

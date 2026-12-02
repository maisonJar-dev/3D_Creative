"""ffmpeg / ffprobe wrapper. Every audio/video operation in the app goes through here."""

from __future__ import annotations

import json
import subprocess
import tempfile
import zipfile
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

    def thumbnail(self, src: Path, dest: Path, width: int = 960) -> Path:
        """Small JPEG copy of a frame (what the agent looks at; keeps tokens low)."""
        self._run(
            [
                self.ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-vf",
                f"scale={width}:-2",
                "-q:v",
                "4",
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
        """Image sequence + audio (+ optional picture-in-picture video) -> H.264/AAC MP4.

        The video is padded with its last frame, then everything is cut to the exact audio length
        (-shortest is unreliable when filters buffer frames).
        """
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
            "-t",
            f"{self.duration(audio):.6f}",
            str(out),
        ]
        self._run(args)
        return out

    def compare_sheet(
        self, reference: Path, frames: list[Path], out: Path, height: int = 540
    ) -> Path:
        """A reference picture beside some frames, all at one height, to compare side by side."""
        inputs = [a for f in [reference, *frames] for a in ("-i", str(f))]
        n = len(frames) + 1
        scaled = "".join(f"[{i}:v]scale=-2:{height},setsar=1[v{i}];" for i in range(n))
        joined = "".join(f"[v{i}]" for i in range(n))
        self._run(
            [
                self.ffmpeg,
                "-v",
                "error",
                "-y",
                *inputs,
                "-filter_complex",
                f"{scaled}{joined}hstack=inputs={n}",
                "-frames:v",
                "1",
                str(out),
            ]
        )
        return out

    def encode_silent(
        self, frames_pattern: Path, fps: float, out: Path, *, start: int = 1, crf: int = 18
    ) -> Path:
        """Image sequence -> H.264 MP4 with no audio (e.g. a turntable from a user's .blend)."""
        self._run(
            [
                self.ffmpeg,
                "-y",
                "-v",
                "error",
                "-framerate",
                f"{fps}",
                "-start_number",
                str(start),
                "-i",
                str(frames_pattern),
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(out),
            ]
        )
        return out


VIDEO_FORMATS = ("mp4", "mp4_1080", "mp4_720", "webm", "gif", "png", "jpg", "frames_zip")
IMAGE_FORMATS = ("png", "jpg")
_SUFFIX = {
    "mp4": ".mp4",
    "mp4_1080": "_1080p.mp4",
    "mp4_720": "_720p.mp4",
    "webm": ".webm",
    "gif": ".gif",
    "png": ".png",
    "jpg": ".jpg",
    "frames_zip": "_frames.zip",
}


def export(media: Media, src: Path, fmt: str, dest_dir: Path, at: float = 0.0) -> Path:
    """Convert a render into the format the user wants to save. Returns the file to download
    (the source itself when no conversion is needed). Conversions are cached until the source
    changes, except single frames, which depend on `at` (seconds)."""
    is_video = src.suffix.lower() in (".mp4", ".webm", ".mov", ".mkv", ".gif")
    allowed = VIDEO_FORMATS if is_video else IMAGE_FORMATS
    if fmt not in allowed:
        raise MediaError(f"Can't save a {src.suffix} as {fmt}; choose one of {', '.join(allowed)}")
    if _SUFFIX[fmt] == src.suffix.lower() and fmt in ("mp4", "png"):
        return src
    frame = is_video and fmt in ("png", "jpg")
    tag = f"_{at:.2f}s".replace(".", "-") if frame else ""
    dest = dest_dir / f"{src.stem}{tag}{_SUFFIX[fmt]}"
    if dest.exists() and dest.stat().st_mtime >= src.stat().st_mtime:
        return dest
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part" + dest.suffix)
    base = [media.ffmpeg, "-y", "-v", "error"]
    audio = is_video and src.suffix.lower() != ".gif" and media.has_audio(src)

    if fmt in ("mp4_1080", "mp4_720"):
        height = 1080 if fmt == "mp4_1080" else 720
        media._run(
            [
                *base,
                "-i",
                str(src),
                "-vf",
                f"scale=-2:'min({height},ih)'",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                *(["-c:a", "aac", "-b:a", "192k"] if audio else ["-an"]),
                "-movflags",
                "+faststart",
                str(tmp),
            ]
        )
    elif fmt == "webm":
        media._run(
            [
                *base,
                "-i",
                str(src),
                "-c:v",
                "libvpx-vp9",
                "-crf",
                "33",
                "-b:v",
                "0",
                "-row-mt",
                "1",
                *(["-c:a", "libopus"] if audio else ["-an"]),
                str(tmp),
            ]
        )
    elif fmt == "gif":  # two-pass palette: far cleaner colours than ffmpeg's default GIF
        vf = (
            "fps=12,scale='min(640,iw)':-1:flags=lanczos,split[a][b];"
            "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a"
        )
        media._run([*base, "-i", str(src), "-vf", vf, "-loop", "0", str(tmp)])
    elif frame:
        media._run(
            [
                *base,
                "-ss",
                f"{max(at, 0):.3f}",
                "-i",
                str(src),
                "-frames:v",
                "1",
                *(["-q:v", "2"] if fmt == "jpg" else []),
                str(tmp),
            ]
        )
    elif fmt == "jpg":  # still image -> JPEG
        media._run([*base, "-i", str(src), "-q:v", "2", str(tmp)])
    elif fmt == "frames_zip":
        with tempfile.TemporaryDirectory() as td:
            media._run([*base, "-i", str(src), str(Path(td) / "%05d.png")])
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # PNGs are already compressed
                for f in sorted(Path(td).glob("*.png")):
                    z.write(f, f"{src.stem}/{f.name}")
    else:  # mp4 from a non-mp4 source
        media._run(
            [
                *base,
                "-i",
                str(src),
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                *(["-c:a", "aac"] if audio else ["-an"]),
                str(tmp),
            ]
        )
    tmp.replace(dest)
    return dest

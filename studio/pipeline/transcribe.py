from __future__ import annotations

from pathlib import Path
from typing import Protocol

from studio.models import Transcript, Word
from studio.pipeline.reporter import Reporter


class Transcriber(Protocol):
    def transcribe(self, audio: Path, hint: str, reporter: Reporter) -> Transcript: ...


class FasterWhisperTranscriber:
    """Word-level timestamps on CPU or GPU. The model loads once and is reused."""

    def __init__(self, model: str, device: str, compute_type: str) -> None:
        self._spec = (model, device, compute_type)
        self._model = None

    def _load(self):  # noqa: ANN202 - faster_whisper has no stubs
        if self._model is None:
            from faster_whisper import WhisperModel

            name, device, compute = self._spec
            self._model = WhisperModel(name, device=device, compute_type=compute)
        return self._model

    def transcribe(self, audio: Path, hint: str, reporter: Reporter) -> Transcript:
        reporter.progress(0.0, f"Loading Whisper model '{self._spec[0]}'")
        segments, info = self._load().transcribe(
            str(audio), word_timestamps=True, vad_filter=True, initial_prompt=hint[:800] or None
        )
        words: list[Word] = []
        for seg in segments:
            for w in seg.words or []:
                words.append(Word(word=w.word.strip(), start=float(w.start), end=float(w.end)))
            if info.duration:
                reporter.progress(min(seg.end / info.duration, 1.0), f"Transcribed {seg.end:.0f}s")
        return Transcript(duration=float(info.duration), language=info.language or "", words=words)

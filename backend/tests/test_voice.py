"""Voice pipeline behaviour that does not need a microphone or speakers."""

from __future__ import annotations

import asyncio
import time

import numpy as np

from jarvis.errors import VoiceError
from jarvis.events.types import AssistantState, Event, Topics
from jarvis.voice.pipeline import VoicePipeline
from jarvis.voice.stt import OpenAIWhisperSTT
from jarvis.voice.tts import _pyttsx3_rate


class _FakeSTT:
    name = "fake-stt"

    def __init__(self, text: str) -> None:
        self.text = text

    async def transcribe(self, samples: np.ndarray, sample_rate: int) -> str:
        return self.text

    async def close(self) -> None:
        pass


class _FakeTTS:
    name = "fake-tts"

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        return np.zeros(1600, dtype=np.float32), 16000

    async def close(self) -> None:
        pass


class _FakePlayer:
    def __init__(self, *, fail_open: bool = False) -> None:
        self.fail_open = fail_open
        self.chunks: list[np.ndarray] = []

    async def open(self, rate: int) -> None:
        if self.fail_open:
            raise VoiceError("no output device")

    async def write(self, block: np.ndarray) -> bool:
        self.chunks.append(block)
        return True

    async def close(self) -> None:
        pass

    def cancel(self) -> None:
        pass


def test_pyttsx3_rate_parsing():
    assert _pyttsx3_rate("+25%") == 225
    assert _pyttsx3_rate("-50%") == 90
    assert _pyttsx3_rate("200") == 200
    assert _pyttsx3_rate("nonsense", default=180) == 180
    assert _pyttsx3_rate("5") == 50
    assert _pyttsx3_rate("9999") == 400


async def test_openai_whisper_sends_multipart_with_boundary():
    stt = OpenAIWhisperSTT("http://127.0.0.1:8000/v1", None, "whisper-1")
    request = stt._client.build_request(
        "POST",
        "/audio/transcriptions",
        files={"file": ("audio.wav", b"RIFF", "audio/wav")},
        data={"model": "whisper-1"},
    )
    assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
    await stt.close()


async def test_stt_runs_in_background(settings, bus):
    class _BlockingSTT:
        name = "blocking"

        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def transcribe(self, samples: np.ndarray, sample_rate: int) -> str:
            self.started.set()
            await self.release.wait()
            return ""

        async def close(self) -> None:
            pass

    pipeline = VoicePipeline(settings, bus)
    stt = _BlockingSTT()
    pipeline.stt = stt
    pipeline._utterance = [np.zeros(1600, dtype=np.float32)]

    pipeline._start_finalize()

    assert pipeline._stt_busy is True
    assert pipeline._utterance == []
    await asyncio.wait_for(stt.started.wait(), timeout=1)
    stt.release.set()
    assert pipeline._stt_task is not None
    await pipeline._stt_task
    assert pipeline._stt_busy is False
    assert pipeline._stt_task is None
    await pipeline.stop()


async def test_bare_wake_word_arms_follow_up_window(settings, bus):
    settings.voice.require_wake_word = True
    pipeline = VoicePipeline(settings, bus)
    pipeline.stt = _FakeSTT("Jarvis")
    pipeline._utterance = [np.zeros(1600, dtype=np.float32)]

    await pipeline._finalize_utterance()

    assert pipeline.state == AssistantState.LISTENING
    assert pipeline._conversation_open_until > time.monotonic()
    await pipeline.stop()


async def test_speak_does_not_duplicate_assistant_transcript(settings, bus):
    pipeline = VoicePipeline(settings, bus)
    pipeline.available = True
    pipeline.tts = _FakeTTS()
    pipeline.player = _FakePlayer()
    transcripts: list[dict] = []
    bus.subscribe(Topics.ASSISTANT_TRANSCRIPT, lambda e: transcripts.append(e.data))

    await pipeline._on_speak(Event(topic=Topics.VOICE_SPEAK, data={"text": "hello"}))

    assert transcripts == []
    assert pipeline.state == AssistantState.IDLE
    await pipeline.stop()


async def test_playback_failure_returns_to_idle(settings, bus):
    pipeline = VoicePipeline(settings, bus)
    pipeline.available = True
    pipeline.tts = _FakeTTS()
    pipeline.player = _FakePlayer(fail_open=True)
    errors: list[dict] = []
    bus.subscribe(Topics.VOICE_ERROR, lambda e: errors.append(e.data))

    await pipeline._on_speak(Event(topic=Topics.VOICE_SPEAK, data={"text": "hello"}))

    assert pipeline.state == AssistantState.IDLE
    assert errors and "output device" in errors[0]["error"]
    await pipeline.stop()

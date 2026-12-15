"""Voice pipeline: mic → VAD → wake word → STT → (agent) → TTS → speaker.

State machine (mirrored to the frontend as ``assistant.state``):

    IDLE ──speech detected──▶ LISTENING ──silence──▶ THINKING ──reply──▶ SPEAKING ──▶ IDLE
      ▲                            │                     │                 │
      └──────── not woken ─────────┴──── error ──────────┴──── barge-in ───┘

Barge-in: while SPEAKING, new user speech cancels playback immediately and
returns to LISTENING.

Everything optional (mic, STT, TTS) degrades loudly: a missing dependency
publishes ``voice.skipped`` with a reason instead of silently pretending.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import numpy as np

from sakkath.config import Settings
from sakkath.errors import NotConfiguredError, VoiceError
from sakkath.events.bus import EventBus
from sakkath.events.types import AssistantState, Event, Topics
from sakkath.logging_setup import get_logger
from sakkath.voice.audio import AudioAnalyser, Microphone, Player
from sakkath.voice.stt import STTProvider, build_stt
from sakkath.voice.tts import TTSProvider, build_tts
from sakkath.voice.vad import Vad, build_vad
from sakkath.voice.wake import WakeWordDetector

log = get_logger("voice.pipeline")

ANALYSIS_PERIOD = 1.0 / 30.0   # audio.frame rate
SPEECH_LINE_MAX = 180


def _speech_lines(text: str, max_chars: int = SPEECH_LINE_MAX) -> list[str]:
    parts = [part.strip() for part in re.split(r"[\r\n]+", text) if part.strip()]
    lines: list[str] = []
    for part in parts:
        for sentence in re.split(r"(?<=[.!?;:])\s+", part):
            sentence = sentence.strip()
            if not sentence:
                continue
            while len(sentence) > max_chars:
                cut = sentence.rfind(" ", 0, max_chars)
                if cut < max_chars // 2:
                    cut = max_chars
                lines.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if sentence:
                lines.append(sentence)
    return lines


class VoicePipeline:
    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self.settings = settings
        self.voice_cfg = settings.voice
        self.bus = bus
        self.state = AssistantState.IDLE

        self.vad: Vad = build_vad(
            self.voice_cfg.sample_rate, self.voice_cfg.frame_ms,
            self.voice_cfg.vad_energy_threshold, self.voice_cfg.vad_silence_ms,
            self.voice_cfg.speech_min_ms,
        )
        self.wake = WakeWordDetector(self.voice_cfg.wake_words,
                                     enabled=self.voice_cfg.require_wake_word)
        self.mic = Microphone(self.voice_cfg.sample_rate, self.voice_cfg.frame_ms,
                              self.voice_cfg.input_device)
        self.player = Player(self.voice_cfg.output_device)
        self.mic_analyser = AudioAnalyser(self.voice_cfg.sample_rate)

        self.stt: STTProvider | None = None
        self.tts: TTSProvider | None = None

        self._task: asyncio.Task[None] | None = None
        self._stt_task: asyncio.Task[None] | None = None
        self._speak_lock = asyncio.Lock()
        self._running = False
        self._starting = False
        self._task: asyncio.Task | None = None
        self._stt_task: asyncio.Task | None = None
        self._stt_busy = False
        self._speak_lock = asyncio.Lock()
        self._preloading = False
        self._conversation_open_until = 0.0
        self._last_analysis = 0.0
        self._subs: list[str] = []
        self.available = False
        self.unavailable_reason: str | None = None
        self._subs.append(self.bus.subscribe(Topics.VOICE_SPEAK, self._on_speak,
                                             source="voice"))
        self._subs.append(self.bus.subscribe(Topics.ASSISTANT_STOP, self._on_stop,
                                             source="voice"))

    # ------------------------------------------------------------------ life
    async def start(self) -> None:
        if self.available or self._running or self._starting:
            return
        if not self.voice_cfg.enabled:
            self.unavailable_reason = "voice.enabled = false in config"
            await self._publish_skipped()
            log.info("voice pipeline disabled by config")
            return

        self._starting = True
        try:
            # Constructing the STT/TTS providers loads real resources (Whisper
            # weights are downloaded/read from disk, the TTS engine is initialised)
            # which is CPU/disk/network bound and can take tens of seconds. Run it
            # off the event loop — otherwise the whole server, WebSocket included,
            # freezes while the models load.
            self.stt = await asyncio.to_thread(build_stt, self.settings)

            try:
                self.tts = await asyncio.to_thread(build_tts, self.settings)
            except Exception as exc:  # noqa: BLE001 - speech output is optional
                self.tts = None
                log.warning("TTS unavailable; microphone/STT will still run", extra={"reason": str(exc)})

            await self.mic.start()

            self.available = True
            self._running = True
            self._task = asyncio.create_task(self._capture_loop(), name="voice-capture")
            log.info("voice pipeline started", extra={
                "stt": self.stt.name, "tts": (self.tts.name if self.tts else "none"),
                "wake_words": ",".join(self.voice_cfg.wake_words),
            })
        except NotConfiguredError as exc:
            self.unavailable_reason = exc.message
            await self._publish_skipped()
            log.warning("voice pipeline unavailable", extra={"reason": exc.message})
            await self._cleanup_partial()
        except Exception as exc:  # noqa: BLE001
            self.unavailable_reason = f"{type(exc).__name__}: {exc}"
            await self._publish_skipped()
            log.warning("voice pipeline failed to start", extra={"reason": self.unavailable_reason})
            await self._cleanup_partial()
        finally:
            self._starting = False

    async def _ensure_tts(self) -> TTSProvider:
        if self.tts is None:
            self.tts = await asyncio.to_thread(build_tts, self.settings)
        return self.tts

    async def preload(self) -> None:
        """Warm the STT/TTS caches in the background so the first MIC enable is
        fast. Never opens the microphone. Best-effort: failures are logged, not
        raised, and the pipeline still reports them when actually started."""
        if not self.voice_cfg.enabled or self.stt is not None or self._preloading:
            return
        self._preloading = True
        try:
            stt = await asyncio.to_thread(build_stt, self.settings)
            tts = await asyncio.to_thread(build_tts, self.settings)
            await stt.close()
            await tts.close()
            log.info("voice models preloaded", extra={"stt": stt.name, "tts": tts.name})
        except NotConfiguredError as exc:
            self.unavailable_reason = exc.message
            log.info("voice preload skipped", extra={"reason": exc.message})
        except Exception as exc:  # noqa: BLE001
            self.unavailable_reason = f"{type(exc).__name__}: {exc}"
            log.warning("voice preload failed", extra={"reason": self.unavailable_reason})
        finally:
            self._preloading = False

    async def stop(self) -> None:
        self._running = False
        self.player.cancel()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        if self._stt_task is not None:
            self._stt_task.cancel()
            try:
                await self._stt_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._stt_task = None
        self._stt_busy = False
        await self.mic.stop()
        if self.stt:
            await self.stt.close()
            self.stt = None
        self.available = False
        log.info("microphone stopped (speech output stays available)")

    async def _cleanup_partial(self) -> None:
        await self.mic.stop()
        if self.stt:
            await self.stt.close()
            self.stt = None

    async def dispose(self) -> None:
        await self.stop()
        for sub in self._subs:
            self.bus.unsubscribe(sub)
        self._subs.clear()
        await self.player.close()
        if self.tts:
            await self.tts.close()
            self.tts = None

    async def _publish_skipped(self) -> None:
        await self.bus.publish(Topics.VOICE_SKIPPED,
                               {"reason": self.unavailable_reason or "unknown"},
                               source="voice")

    def open_conversation(self, seconds: float = 15.0) -> None:
        """Push-to-talk: accept the next utterance without a wake word.

        Called when the user arms the mic from the HUD (``voice.toggle on``);
        a 15 s window also opens automatically for 30 s after each reply so
        follow-ups don't need repeating the wake word.
        """
        self._conversation_open_until = time.monotonic() + max(0.0, float(seconds))

    def close_conversation(self) -> None:
        self._conversation_open_until = 0.0

    # ---------------------------------------------------------------- states
    async def _set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        await self.bus.publish(Topics.ASSISTANT_STATE, {"state": state}, source="voice")
        await self.bus.publish(Topics.VOICE_STATE, {"state": state}, source="voice")

    # ----------------------------------------------------------- capture loop
    async def _capture_loop(self) -> None:
        frame_ms = self.voice_cfg.frame_ms
        max_ms = self.voice_cfg.max_utterance_ms
        while self._running:
            frame = await asyncio.to_thread(self.mic.read, 0.05)
            if frame is None:
                continue
            try:
                await self._handle_frame(frame, frame_ms, max_ms)
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.error("voice frame handler crashed", exc_info=True)

    async def _handle_frame(self, frame: np.ndarray, frame_ms: float,
                            max_ms: float) -> None:
        update = self.vad.process(frame)

        # -------- while SAKKATH is talking: watch for barge-in -------------
        if self.state == AssistantState.SPEAKING:
            if update.started and self.voice_cfg.barge_in:
                self.player.cancel()
                await self.bus.publish(Topics.VOICE_BARGE_IN,
                                       {"level": round(update.level, 4)}, source="voice")
                log.info("barge-in detected — stopping playback")
                await self._begin_utterance(frame, frame_ms)
            return

        # -------- one transcription at a time (no whisper pile-up) ---------
        if self._stt_busy and not self._in_utterance:
            await self._maybe_publish_mic_frame(frame)
            return

        # -------- utterance in progress -----------------------------------
        if self._in_utterance:
            self._utterance.append(frame)
            self._utterance_ms += frame_ms
            if self._utterance_ms >= max_ms:
                self._start_finalize()
                return
            if update.ended:
                self._start_finalize()
            return

        # -------- idle: look for speech onset -----------------------------
        if update.started:
            await self._begin_utterance(frame, frame_ms)
        elif self.state == AssistantState.LISTENING:
            await self._set_state(AssistantState.IDLE)

        await self._maybe_publish_mic_frame(frame)

    async def _begin_utterance(self, frame: np.ndarray, frame_ms: float) -> None:
        self._utterance = [frame]
        self._utterance_ms = frame_ms
        self._in_utterance = True
        await self._set_state(AssistantState.LISTENING)

    async def _maybe_publish_mic_frame(self, frame: np.ndarray) -> None:
        now = time.monotonic()
        if now - self._last_analysis < ANALYSIS_PERIOD:
            return
        self._last_analysis = now
        analysis = self.mic_analyser.analyse(frame)
        analysis["source"] = "mic"
        await self.bus.publish(Topics.AUDIO_FRAME, analysis, source="voice")

    # ------------------------------------------------------------- STT step
    def _take_utterance(self) -> np.ndarray:
        samples = (np.concatenate(self._utterance)
                   if self._utterance else np.zeros(0, np.float32))
        self._utterance = []
        self._utterance_ms = 0.0
        self._in_utterance = False
        self.vad.reset()
        return samples

    def _start_finalize(self) -> None:
        """Transcribe in the background so the capture loop keeps draining mic frames."""
        if self._stt_busy:
            return
        samples = self._take_utterance()
        self._stt_busy = True
        self._stt_task = asyncio.create_task(
            self._process_utterance(samples), name="voice-transcribe")

    async def _finalize_utterance(self) -> None:
        samples = self._take_utterance()
        self._stt_busy = True
        await self._process_utterance(samples)

    async def _process_utterance(self, samples: np.ndarray) -> None:
        task = asyncio.current_task()
        try:
            if samples.size < int(self.voice_cfg.sample_rate * 0.05):
                if self._running and not task.cancelled():
                    await self._set_state(AssistantState.IDLE)
                return

            if self._running and not task.cancelled():
                await self._set_state(AssistantState.THINKING)
            conversation_open = time.monotonic() < self._conversation_open_until

            try:
                assert self.stt is not None
                text = await self.stt.transcribe(samples, self.voice_cfg.sample_rate)
            except asyncio.CancelledError:
                raise
            except NotConfiguredError as exc:
                self.unavailable_reason = exc.message
                if self._running and not task.cancelled():
                    await self._publish_skipped()
                    await self._set_state(AssistantState.ERROR)
                return
            except VoiceError as exc:
                log.warning("transcription failed", extra={"error": exc.message})
                if self._running and not task.cancelled():
                    await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT,
                                           {"role": "user", "text": "", "final": True,
                                            "error": exc.message}, source="voice")
                    await self._set_state(AssistantState.ERROR)
                return
        finally:
            self._stt_busy = False
            if self._stt_task is task:
                self._stt_task = None

        if not self._running or task.cancelled():
            return

        text = (text or "").strip()
        if not text:
            await self._set_state(AssistantState.IDLE)
            return

        wake = self.wake.feed(text, conversation_open=conversation_open)
        await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT, {
            "role": "user", "text": wake.text, "final": True,
            "wake_word": wake.was_triggered, "follow_up": wake.follow_up,
            "ignored": not wake.woke,
        }, source="voice")

        if not wake.woke:
            log.debug("utterance ignored (no wake word)", extra={"text": text[:60]})
            await self._set_state(AssistantState.IDLE)
            return

        if not wake.text:
            # A bare wake word arms the mic: accept the follow-up utterance
            # without requiring the wake word again.
            self.open_conversation()
            await self.bus.publish(Topics.VOICE_WAKE, {"wake": True}, source="voice")
            await self._set_state(AssistantState.LISTENING)
            return

        await self.bus.publish(Topics.VOICE_WAKE, {"wake": True}, source="voice")
        await self.bus.publish(Topics.VOICE_UTTERANCE, {
            "text": wake.text, "follow_up": wake.follow_up,
        }, source="voice")

    async def _on_stop(self, _event: Event) -> None:
        self.player.cancel()
        if self.state in {AssistantState.SPEAKING, AssistantState.THINKING}:
            await self._set_state(AssistantState.IDLE)

    # ------------------------------------------------------------- TTS step
    async def _on_speak(self, event: Event) -> None:
        # A barge-in request can be answered while the previous reply is still
        # synthesising; serialise so two writers never share the output stream.
        async with self._speak_lock:
            await self._speak(event)

    async def _speak(self, event: Event) -> None:
        text = str(event.data.get("text", "")).strip()
        if not text:
            await self._set_state(AssistantState.IDLE)
            return
        lines = _speech_lines(text)
        if not lines:
            await self._set_state(AssistantState.IDLE)
            return

        await self._set_state(AssistantState.SPEAKING)
        player_open = False
        try:
            tts = await self._ensure_tts()
            for index, line in enumerate(lines):
                if self.state != AssistantState.SPEAKING:
                    return
                await self.bus.publish(Topics.VOICE_LINE, {
                    "text": line, "index": index, "total": len(lines),
                }, source="voice")
                if self.state != AssistantState.SPEAKING:
                    return
                samples, rate = await tts.synthesize(line)
                if self.state != AssistantState.SPEAKING:
                    return
                if not player_open:
                    await self.player.open(rate)
                    player_open = True
                if self.state != AssistantState.SPEAKING:
                    return
                analyser = AudioAnalyser(rate)
                chunk_size = max(1, int(rate * 0.05))
                offset = 0
                while offset < len(samples):
                    chunk = samples[offset:offset + chunk_size]
                    offset += chunk_size
                    analysis = analyser.analyse(chunk)
                    analysis["source"] = "tts"
                    await self.bus.publish(Topics.AUDIO_FRAME, analysis, source="voice")
                    if not await self.player.write(chunk):
                        break
                if self.state != AssistantState.SPEAKING:
                    return
                if index < len(lines) - 1:
                    await asyncio.sleep(0.12)
        except NotConfiguredError as exc:
            await self.bus.publish(Topics.VOICE_SKIPPED, {"reason": exc.message},
                                   source="voice")
            await self._set_state(AssistantState.IDLE)
            return
        except VoiceError as exc:
            log.warning("tts failed", extra={"error": exc.message})
            await self.bus.publish(Topics.VOICE_ERROR, {"error": exc.message},
                                   source="voice")
            await self._set_state(AssistantState.ERROR)
            await self._set_state(AssistantState.IDLE)
            return
        finally:
            if player_open:
                await self.player.close()

        self._conversation_open_until = time.monotonic() + 30.0
        if self.state == AssistantState.SPEAKING:
            await self._set_state(AssistantState.IDLE)

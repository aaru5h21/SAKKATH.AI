"""Text-to-speech providers.

  * ``pyttsx3``  (default) — offline, uses the OS speech engine (SAPI5 on
    Windows). No network, no API key.
  * ``edge_tts`` — neural voices over the network; needs the ``edge-tts``
    package **and** an ffmpeg binary to decode the returned MP3.

Providers return float32 mono samples + sample rate, which the Player streams
and the AudioAnalyser turns into ``audio.frame`` events.
"""

from __future__ import annotations

import asyncio
import base64
import io
import queue
import re
import shutil
import sys
import tempfile
import threading
import wave
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from sakkath.config import Settings, resolve_secret
from sakkath.errors import NotConfiguredError, VoiceError
from sakkath.logging_setup import get_logger

log = get_logger("voice.tts")


class TTSProvider(Protocol):
    name: str
    sample_rate: int

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]: ...

    async def close(self) -> None: ...


class Pyttsx3TTS:
    """Offline OS text-to-speech (Windows SAPI5 / macOS say / espeak)."""

    name = "pyttsx3"
    sample_rate = 22050

    def __init__(self, rate: int = 180, voice: str | None = None) -> None:
        self.rate = rate
        self.voice = voice
        self._lock = asyncio.Lock()

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = text.strip()
        if not text:
            raise VoiceError("cannot synthesize empty text")

        def _speak(path: str) -> None:
            import pyttsx3

            engine = pyttsx3.init()
            try:
                engine.setProperty("rate", self.rate)
                if self.voice:
                    for v in engine.getProperty("voices"):
                        if self.voice.lower() in (v.id or "").lower() or \
                           self.voice.lower() in (v.name or "").lower():
                            engine.setProperty("voice", v.id)
                            break
                engine.save_to_file(text, path)
                engine.runAndWait()
            finally:
                try:
                    engine.stop()
                except Exception:  # pragma: no cover
                    pass

        async with self._lock:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = tmp.name
            try:
                await asyncio.to_thread(_speak, tmp_path)
                samples, rate = await asyncio.to_thread(_read_wav, tmp_path)
            finally:
                Path(tmp_path).unlink(missing_ok=True)
        return samples, rate

    async def close(self) -> None:
        """Nothing to release — each synthesize() creates and stops its own engine."""


class EdgeTTS:
    """Microsoft Edge neural voices (network). Requires ffmpeg for MP3 decode."""

    name = "edge_tts"
    sample_rate = 24000

    def __init__(self, voice: str = "en-US-GuyNeural", rate: str = "+0%") -> None:
        self.voice = voice
        self.rate = rate

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = text.strip()
        if not text:
            raise VoiceError("cannot synthesize empty text")
        try:
            import edge_tts
        except ImportError as exc:
            raise NotConfiguredError("edge-tts is not installed (pip install edge-tts)") from exc

        if shutil.which("ffmpeg") is None:
            raise NotConfiguredError(
                "voice.tts_provider=edge_tts needs an ffmpeg binary on PATH to decode "
                "audio; use voice.tts_provider=pyttsx3 for offline speech"
            )

        communicate = edge_tts.Communicate(text, self.voice, rate=self.rate)
        chunks: list[bytes] = []
        try:
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    chunks.append(chunk["data"])
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"edge-tts synthesis failed: {exc}") from exc
        if not chunks:
            raise VoiceError("edge-tts returned no audio")
        mp3 = b"".join(chunks)
        return await asyncio.to_thread(_decode_mp3, mp3)

    async def close(self) -> None:
        """No persistent resources (each synthesize() streams independently)."""


class FishAudioTTS:
    name = "fish_audio"
    sample_rate = 24000

    def __init__(self, base_url: str, api_key: str, model: str,
                 reference_id: str = "", audio_format: str = "wav",
                 timeout_s: float = 60.0) -> None:
        import httpx

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "model": model,
        }
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers,
            timeout=httpx.Timeout(timeout_s, connect=10.0))
        self.reference_id = reference_id
        self.audio_format = audio_format.lower() or "wav"

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = text.strip()
        if not text:
            raise VoiceError("cannot synthesize empty text")
        payload: dict[str, Any] = {"text": text, "format": self.audio_format}
        if self.reference_id:
            payload["reference_id"] = self.reference_id
        import httpx

        try:
            response = await self._client.post("/v1/tts", json=payload)
        except httpx.HTTPError as exc:
            raise VoiceError(f"Fish Audio request failed: {exc}") from exc
        if response.status_code in {401, 403}:
            raise NotConfiguredError("Fish Audio credentials rejected")
        if response.status_code >= 400:
            raise VoiceError(f"Fish Audio failed ({response.status_code}): "
                             f"{response.text[:300]}")
        return _decode_audio_bytes(response.content, self.audio_format,
                                   response.headers.get("content-type", ""))

    async def close(self) -> None:
        await self._client.aclose()


class GeminiTTS:
    name = "gemini_tts"
    sample_rate = 24000

    def __init__(self, base_url: str, api_key: str, model: str,
                 voice: str = "Kore", timeout_s: float = 60.0) -> None:
        import httpx

        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s, connect=10.0))
        self.api_key = api_key
        self.model = model
        self.voice = voice

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = text.strip()
        if not text:
            raise VoiceError("cannot synthesize empty text")
        body = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": self.voice}
                    }
                },
            },
        }
        import httpx

        try:
            response = await self._client.post(
                f"/models/{self.model}:generateContent",
                params={"key": self.api_key}, json=body)
        except httpx.HTTPError as exc:
            raise VoiceError(f"Gemini TTS request failed: {exc}") from exc
        if response.status_code in {401, 403}:
            raise NotConfiguredError("Gemini TTS credentials rejected")
        if response.status_code >= 400:
            raise VoiceError(f"Gemini TTS failed ({response.status_code}): "
                             f"{response.text[:300]}")
        try:
            candidates = response.json().get("candidates") or []
            parts = candidates[0]["content"]["parts"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise VoiceError("Gemini TTS returned no audio") from exc
        for part in parts:
            inline = part.get("inlineData") or part.get("inline_data") or {}
            data = inline.get("data") or inline.get("bytes")
            if not data:
                continue
            mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
            try:
                audio = base64.b64decode(data)
            except Exception as exc:
                raise VoiceError("Gemini TTS returned invalid audio") from exc
            return _decode_audio_bytes(audio, mime, mime)
        raise VoiceError("Gemini TTS returned no audio")

    async def close(self) -> None:
        await self._client.aclose()


class ElevenLabsTTS:
    name = "elevenlabs"
    sample_rate = 24000

    def __init__(self, base_url: str, api_key: str, voice_id: str,
                 model_id: str, output_format: str, timeout_s: float = 60.0) -> None:
        import httpx

        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            headers={"xi-api-key": api_key},
        )
        self.voice_id = voice_id
        self.model_id = model_id
        self.output_format = output_format
        self._rate_map = {"pcm_16000": 16000, "pcm_22050": 22050,
                          "pcm_24000": 24000, "pcm_44100": 44100}

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = text.strip()
        if not text:
            raise VoiceError("cannot synthesize empty text")
        body = {
            "text": text,
            "model_id": self.model_id,
            "output_format": self.output_format,
            "voice_settings": {
                "stability": 0.45,
                "similarity_boost": 0.75,
                "style": 0.0,
                "use_speaker_boost": True,
            },
        }
        import httpx

        try:
            response = await self._client.post(
                f"/text-to-speech/{self.voice_id}", json=body)
        except httpx.HTTPError as exc:
            raise VoiceError(f"ElevenLabs TTS request failed: {exc}") from exc
        if response.status_code in {401, 403}:
            raise NotConfiguredError("ElevenLabs credentials rejected")
        if response.status_code >= 400:
            raise VoiceError(f"ElevenLabs TTS failed ({response.status_code})")
        rate = self._rate_map.get(self.output_format, 24000)
        return _pcm16_wav_bytes(response.content, rate)

    async def close(self) -> None:
        await self._client.aclose()


class FallbackTTS:
    name = "fallback"
    sample_rate = 0

    def __init__(self, primary: TTSProvider, fallback: TTSProvider) -> None:
        self._primary = primary
        self._fallback = fallback
        self._warned = False

    async def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        try:
            return await self._primary.synthesize(text)
        except (VoiceError, NotConfiguredError) as exc:
            if not self._warned:
                log.warning("tts fallback engaged", extra={
                    "primary": self._primary.name,
                    "fallback": self._fallback.name,
                    "reason": exc.message,
                })
                self._warned = True
            return await self._fallback.synthesize(text)

    async def close(self) -> None:
        for provider in (self._primary, self._fallback):
            try:
                await provider.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _read_wav(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    if width != 2:
        raise VoiceError(f"unsupported WAV sample width: {width}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _decode_mp3(payload: bytes) -> tuple[np.ndarray, int]:
    return _decode_compressed(payload)


def _decode_compressed(payload: bytes) -> tuple[np.ndarray, int]:
    import subprocess

    if shutil.which("ffmpeg") is None:
        raise NotConfiguredError(
            "decoding compressed TTS audio needs an ffmpeg binary on PATH")
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le",
         "-ac", "1", "-ar", "24000", "pipe:1"],
        input=payload, capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise VoiceError(f"ffmpeg decode failed: {proc.stderr.decode(errors='ignore')[:200]}")
    samples = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    if samples.size == 0:
        raise VoiceError("ffmpeg produced no audio")
    return samples, 24000


def _read_wav_bytes(payload: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(payload), "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    if width != 2:
        raise VoiceError(f"unsupported WAV sample width: {width}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _pcm16_wav_bytes(payload: bytes, rate: int) -> tuple[np.ndarray, int]:
    data = np.frombuffer(payload, dtype="<i2").astype(np.float32) / 32768.0
    if data.size == 0:
        raise VoiceError("TTS returned no PCM samples")
    return data, max(8000, min(int(rate), 48000))


def _decode_audio_bytes(payload: bytes, fmt: str,
                        mime: str = "") -> tuple[np.ndarray, int]:
    hint = f"{fmt} {mime}".lower()
    if "wav" in hint or "wave" in hint:
        return _read_wav_bytes(payload)
    match = re.search(r"(?:rate|samplerate)=(\d+)", hint)
    if "pcm" in hint or "l16" in hint or "raw" in hint:
        return _pcm16_wav_bytes(payload, int(match.group(1)) if match else 24000)
    return _decode_compressed(payload)


def _pyttsx3_rate(value: str, default: int = 180) -> int:
    text = str(value or "").strip()
    if text.endswith("%"):
        try:
            percent = int(text[:-1])
        except ValueError:
            return default
        return max(50, min(400, round(default * (1 + percent / 100))))
    try:
        return max(50, min(400, int(text)))
    except ValueError:
        return default


def build_tts(settings: Settings) -> TTSProvider:
    provider = settings.voice.tts_provider
    if provider == "pyttsx3":
        try:
            import pyttsx3  # noqa: F401
        except ImportError as exc:
            raise NotConfiguredError("pyttsx3 is not installed (pip install pyttsx3)") from exc
        return Pyttsx3TTS(rate=_pyttsx3_rate(settings.voice.tts_rate),
                          voice=settings.voice.tts_voice or None)
    if provider == "edge_tts":
        return EdgeTTS(settings.voice.tts_voice, settings.voice.tts_rate)
    if provider == "fish_audio":
        key = resolve_secret(settings.voice.fish_audio_api_key_env)
        if not key:
            raise NotConfiguredError(
                f"voice.tts_provider=fish_audio requires "
                f"${settings.voice.fish_audio_api_key_env}")
        return FishAudioTTS(
            settings.voice.fish_audio_base_url, key,
            settings.voice.fish_audio_model,
            settings.voice.fish_audio_reference_id,
            settings.voice.fish_audio_format,
            timeout_s=settings.llm.timeout_s,
        )
    if provider == "elevenlabs":
        key = resolve_secret(settings.voice.elevenlabs_api_key_env)
        if not key:
            raise NotConfiguredError(
                f"voice.tts_provider=elevenlabs requires "
                f"${settings.voice.elevenlabs_api_key_env}")
        primary = ElevenLabsTTS(
            settings.voice.elevenlabs_base_url, key,
            settings.voice.elevenlabs_voice_id,
            settings.voice.elevenlabs_model_id,
            settings.voice.elevenlabs_output_format,
            timeout_s=settings.llm.timeout_s,
        )
        try:
            import pyttsx3  # noqa: F401
        except ImportError:
            return primary
        fallback = Pyttsx3TTS(rate=_pyttsx3_rate(settings.voice.tts_rate),
                              voice=settings.voice.tts_voice or None)
        return FallbackTTS(primary, fallback)
    if provider == "gemini_tts":
        key = resolve_secret(settings.voice.gemini_api_key_env)
        if not key:
            raise NotConfiguredError(
                f"voice.tts_provider=gemini_tts requires "
                f"${settings.voice.gemini_api_key_env}")
        return GeminiTTS(
            settings.voice.gemini_tts_base_url, key,
            settings.voice.gemini_tts_model, settings.voice.gemini_tts_voice,
            timeout_s=settings.llm.timeout_s,
        )
    raise NotConfiguredError(f"unknown voice.tts_provider: {provider}")

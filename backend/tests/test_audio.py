"""Audio analysis: real RMS/FFT bands and beat detection (no randomness)."""

import numpy as np
import pytest

from sakkath.voice.audio import AudioAnalyser, Microphone, RingBuffer

SR = 16000


def _tone(freq, seconds=0.1, amp=0.5):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_silence_is_zero():
    a = AudioAnalyser(SR)
    out = a.analyse(np.zeros(SR // 10, dtype=np.float32))
    assert out["rms"] == pytest.approx(0.0, abs=1e-6)
    assert max(out["bands"]) == pytest.approx(0.0, abs=1e-6)
    assert out["beat_detected"] is False


def test_tone_energy_lands_in_a_band():
    a = AudioAnalyser(SR)
    for _ in range(4):
        out = a.analyse(_tone(440))
    bands = out["bands"]
    assert out["rms"] > 0.1
    assert any(b > 0.3 for b in bands)
    assert out["bands"][0] < out["bands"][1] + 0.5    # energy not only in DC band


def test_high_tone_differs_from_low_tone():
    low = AudioAnalyser(SR)
    high = AudioAnalyser(SR)
    for _ in range(4):
        lo = low.analyse(_tone(120))
        hi = high.analyse(_tone(6000))
    # the two spectra must be distinguishable (real analysis, not random)
    assert lo["bands"] != hi["bands"]


def test_high_band_survives_tts_sample_rates():
    # TTS streams arrive at 22.05 kHz (pyttsx3) or 24 kHz (edge-tts); a 6 kHz
    # tone must stay in the open-ended top band instead of being overwritten
    # by the frequencies above the fixed 10.24 kHz edge.
    for sample_rate in (22050, 24000):
        analyser = AudioAnalyser(sample_rate)
        t = np.arange(int(sample_rate * 0.1)) / sample_rate
        tone = (0.5 * np.sin(2 * np.pi * 6000 * t)).astype(np.float32)
        out = analyser.analyse(tone)
        assert out["bands"][-1] > 0.3, sample_rate
        assert out["bands"][-1] == max(out["bands"]), sample_rate


def test_bands_are_normalized():
    a = AudioAnalyser(SR)
    out = a.analyse(_tone(1000, amp=3.0))
    assert all(0.0 <= b <= 1.0 for b in out["bands"])
    assert out["beat"] >= 0.0


def test_exactly_eight_bands_for_frontend_contract():
    a = AudioAnalyser(SR)
    assert len(a.analyse(np.zeros(SR // 10, dtype=np.float32))["bands"]) == 8
    assert len(a._smooth_bands) == 8
    assert len(a.analyse(_tone(440))["bands"]) == 8


def test_beat_detected_on_burst():
    a = AudioAnalyser(SR)
    for _ in range(8):
        a.analyse(_tone(300, amp=0.02))
    detected = False
    for _ in range(3):
        out = a.analyse(_tone(300, amp=1.0))
        detected = detected or out["beat_detected"]
    assert detected


def test_deterministic():
    a = AudioAnalyser(SR)
    b = AudioAnalyser(SR)
    sample = _tone(500)
    assert a.analyse(sample) == b.analyse(sample)


def test_microphone_drain_discards_stale_frames():
    mic = Microphone()
    for _ in range(5):
        mic._queue.put_nowait(np.zeros(16, dtype=np.float32))
    assert mic._queue.qsize() == 5

    mic.drain()

    assert mic._queue.empty()


def test_ring_buffer_bounds_and_order():
    rb = RingBuffer(max_seconds=0.01, sample_rate=1000)   # 10 samples max
    rb.push(np.arange(6, dtype=np.float32))
    rb.push(np.arange(6, 12, dtype=np.float32))
    # the oldest whole chunk is dropped once the bound is exceeded
    assert len(rb) == 6
    out = rb.pop_all()
    assert list(out) == [6, 7, 8, 9, 10, 11]
    assert len(rb) == 0

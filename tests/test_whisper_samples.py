"""Whisper gets samples, never a path: faster-whisper 1.2.1 opens a path
through PyAV with `metadata_errors`, which PyAV 19 removed — every file
failed on runtimes installed since 2026-09-29."""

import struct
import types
import wave

import pytest

from wordmute_app.engine import wordmute as engine

np = pytest.importorskip("numpy")
PCM = [0, 1, -1, 16384, -32768, 32767]


def write_wav(path, rate=16000, channels=1):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(struct.pack(f"<{len(PCM)}h", *PCM))


def test_samples_are_the_scale_whisper_expects(tmp_path):
    write_wav(tmp_path / "a.wav")
    samples = engine._wav_samples(tmp_path / "a.wav")
    assert samples.dtype == np.float32
    assert samples.tolist() == [v / 32768 for v in PCM]


def test_another_format_is_refused_not_misheard(tmp_path):
    write_wav(tmp_path / "a.wav", rate=44100)
    with pytest.raises(RuntimeError, match="44100"):
        engine._wav_samples(tmp_path / "a.wav")


@pytest.mark.parametrize("fast", [False, True])
def test_whisper_is_never_handed_a_path(tmp_path, monkeypatch, fast):
    heard = []

    class Model:
        def __init__(self, model=None):
            pass

        def transcribe(self, audio, **kwargs):
            heard.append(audio)
            word = types.SimpleNamespace(word=" привет", start=0.1, end=0.5)
            return iter([types.SimpleNamespace(words=[word], end=0.5)]), None

    fake = types.ModuleType("faster_whisper")
    fake.BatchedInferencePipeline = Model
    monkeypatch.setitem(engine.sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(engine, "get_whisper_model", lambda *a: Model())
    monkeypatch.setattr(engine, "extract_asr_wav",
                        lambda media, wav: write_wav(wav))
    monkeypatch.setattr(engine, "FAST_MODE", fast)
    media = tmp_path / "v.mp4"
    media.write_bytes(b"x")
    words = engine.transcribe(media, "whisper", "base", "cpu", "ru")
    assert words == [{"w": "привет", "s": 0.1, "e": 0.5}]
    assert isinstance(heard[0], np.ndarray) and len(heard[0]) == len(PCM)

from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf

from voicepqr.audio import AudioError, join_audio, prepare_reference


def tone(path, seconds=4, rate=24000, amplitude=0.2, subtype="PCM_16"):
    samples = amplitude * np.sin(2 * np.pi * 220 * np.arange(int(seconds * rate)) / rate)
    sf.write(path, samples, rate, subtype=subtype)
    return samples


def test_resample_preserves_duration_and_reports_original(tmp_path):
    source, output = tmp_path / "sample.wav", tmp_path / "canonical.wav"
    mono = tone(source, rate=44100)
    sf.write(source, np.column_stack([mono, mono]), 44100)
    report = prepare_reference(source, output)
    audio, rate = sf.read(output)
    assert rate == 24000 and audio.ndim == 1
    assert len(audio) == 96000
    assert report["original_sample_rate"] == 44100
    assert report["original_channels"] == 2
    assert report["duration_seconds"] == 4


@pytest.mark.parametrize("seconds", [0.2, 2.99, 31])
def test_rejects_wrong_reference_duration(tmp_path, seconds):
    tone(tmp_path / "input.wav", seconds=seconds)
    with pytest.raises(AudioError):
        prepare_reference(tmp_path / "input.wav", tmp_path / "out.wav")
    assert not (tmp_path / "out.wav").exists()


def test_silence_is_an_error_not_a_valid_voice(tmp_path):
    sf.write(tmp_path / "silent.wav", np.zeros(24000 * 4), 24000)
    with pytest.raises(AudioError, match="安静"):
        prepare_reference(tmp_path / "silent.wav", tmp_path / "out.wav")


def test_clipping_warning_survives_normalization(tmp_path):
    x = tone(tmp_path / "clipped.wav")
    x[500:1000] = 1.0
    sf.write(tmp_path / "clipped.wav", x, 24000, subtype="FLOAT")
    report = prepare_reference(tmp_path / "clipped.wav", tmp_path / "out.wav")
    assert report["clipping_ratio"] > 0.001
    assert any("削波" in message for message in report["warnings"])


def test_invalid_file_is_rejected(tmp_path):
    (tmp_path / "fake.mp3").write_bytes(b"not an audio file")
    with pytest.raises(AudioError):
        prepare_reference(tmp_path / "fake.mp3", tmp_path / "out.wav")


@pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg is optional in unit-test environments"
)
def test_browser_webm_and_iphone_m4a_decode(tmp_path):
    tone(tmp_path / "sample.wav")
    for extension, codec in [("webm", "libopus"), ("m4a", "aac")]:
        subprocess.run(
            [
                shutil.which("ffmpeg"),
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(tmp_path / "sample.wav"),
                "-c:a",
                codec,
                str(tmp_path / f"sample.{extension}"),
            ],
            check=True,
        )
        report = prepare_reference(tmp_path / f"sample.{extension}", tmp_path / f"{extension}.wav")
        assert 3.9 < report["duration_seconds"] < 4.2


def test_join_uses_actual_rate_and_no_extra_trailing_silence():
    rate = 32000
    part = np.full(rate, 0.2, dtype=np.float32)
    result = join_audio([part, part], rate, pause_ms=200)
    assert len(result) == int(2.2 * rate)
    assert np.all(result[rate : rate + int(0.2 * rate)] == 0)
    assert result[0] == result[-1] == 0


def test_nonfinite_generation_and_silent_generation_fail():
    for signal in [np.full(24000, np.nan), np.zeros(24000)]:
        with pytest.raises(AudioError):
            join_audio([signal], 24000)

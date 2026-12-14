from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from voicepqr.config import Settings
from voicepqr.engine import EngineCancelled, EngineError, VoiceEngine


class SpyQwen:
    """Contract double; test output is a signal and is never a real voice clone."""

    def __init__(self):
        self.prompt_calls = []
        self.generation_calls = []

    def create_voice_clone_prompt(self, **kwargs):
        self.prompt_calls.append(kwargs)
        return ["opaque-test-prompt"]

    def generate_voice_clone(self, **kwargs):
        self.generation_calls.append(kwargs)
        return [np.sin(np.arange(32000) / 20).astype(np.float32) * 0.1], 32000


@pytest.fixture
def reference(tmp_path):
    path = tmp_path / "reference.wav"
    sf.write(path, np.sin(np.arange(96000) / 20) * 0.2, 24000)
    return path


def wired_engine(tmp_path):
    engine = VoiceEngine(Settings(data_dir=tmp_path / "data"))
    engine._model = SpyQwen()
    engine._torch = SimpleNamespace(
        inference_mode=nullcontext,
        random=SimpleNamespace(
            fork_rng=lambda **_: nullcontext(),
            default_generator=SimpleNamespace(manual_seed=lambda _: None),
        ),
        cuda=SimpleNamespace(is_available=lambda: False),
    )
    engine._device, engine._dtype = "cpu", "float32"
    return engine


def test_upstream_contract_prompt_cache_and_sample_rate(tmp_path, reference):
    engine = wired_engine(tmp_path)
    for index in range(2):
        manifest = engine.synthesize(
            reference_path=reference,
            reference_text="你好，这是我的声音。",
            text="今天继续学习。" * 30,
            chunk_chars=120,
            output_path=tmp_path / f"output{index}.wav",
        )
    assert len(engine._model.prompt_calls) == 1
    prompt = engine._model.prompt_calls[0]
    assert prompt["x_vector_only_mode"] is False
    assert isinstance(prompt["ref_audio"], tuple) and prompt["ref_audio"][1] == 24000
    call = engine._model.generation_calls[0]
    assert call["non_streaming_mode"] is True and "instruct" not in call
    assert call["temperature"] == 0.9 and call["max_new_tokens"] == 2048
    assert sf.info(tmp_path / "output1.wav").samplerate == 32000
    assert manifest["sample_rate"] == 32000 and not manifest["synthetic_test_signal"]
    assert [x["seed"] for x in manifest["segments"]] == [42, 43]


def test_transcript_changes_invalidate_prompt_cache(tmp_path, reference):
    engine = wired_engine(tmp_path)
    for transcript in ["第一版逐字稿", "第二版逐字稿"]:
        engine.synthesize(
            reference_path=reference,
            reference_text=transcript,
            text="请朗读这句话。",
            output_path=tmp_path / "out.wav",
        )
    assert len(engine._model.prompt_calls) == 2


def test_cancel_never_publishes_partial_audio(tmp_path, reference):
    engine = wired_engine(tmp_path)
    cancelled = False

    def progress(value, stage):
        nonlocal cancelled
        if value >= 0.95:
            cancelled = True

    with pytest.raises(EngineCancelled):
        engine.synthesize(
            reference_path=reference,
            reference_text="参考声音",
            text="合成文字。",
            output_path=tmp_path / "out.wav",
            progress=progress,
            cancelled=lambda: cancelled,
        )
    assert not (tmp_path / "out.wav").exists()
    assert not (tmp_path / "out.wav.part").exists()


def test_real_engine_failure_does_not_turn_into_mock(tmp_path, reference, monkeypatch):
    engine = VoiceEngine(Settings(data_dir=tmp_path / "data", backend="qwen"))

    def fail():
        raise EngineError("missing real dependency")

    monkeypatch.setattr(engine, "_load", fail)
    with pytest.raises(EngineError, match="missing real dependency"):
        engine.synthesize(
            reference_path=reference,
            reference_text="参考声音",
            text="合成文字。",
            output_path=tmp_path / "out.wav",
        )
    assert not (tmp_path / "out.wav").exists()


def test_mock_is_explicit_and_labeled(tmp_path, reference):
    engine = VoiceEngine(Settings(data_dir=tmp_path / "data", backend="mock"))
    result = engine.synthesize(
        reference_path=reference,
        reference_text="参考声音",
        text="工程测试。",
        output_path=tmp_path / "out.wav",
    )
    assert result["backend"] == "mock" and result["synthetic_test_signal"]


def test_reference_cannot_be_overwritten(tmp_path, reference):
    with pytest.raises(ValueError, match="覆盖"):
        wired_engine(tmp_path).synthesize(
            reference_path=reference,
            reference_text="参考声音",
            text="工程测试。",
            output_path=reference,
        )

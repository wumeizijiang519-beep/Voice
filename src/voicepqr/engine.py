"""Qwen3-TTS adapter. Model loading is lazy; errors never fall back to fake speech."""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from . import __version__
from .audio import AudioError, join_audio
from .config import Settings
from .text import normalize_text, split_text


class EngineCancelled(Exception):
    """The user cancelled a queued job or reached a safe chunk boundary."""


class EngineError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class VoiceEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._model = None
        self._torch = None
        self._lock = threading.Lock()
        self._prompt_cache: OrderedDict[str, object] = OrderedDict()
        self._device = "not_loaded"
        self._dtype = "not_loaded"
        self._resolved_revision: str | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> None:
        if self.loaded:
            return
        try:
            import torch
            from qwen_tts import Qwen3TTSModel
        except ImportError as exc:
            raise EngineError(
                "语音引擎尚未正确安装。请在项目虚拟环境执行安装脚本，"
                "或先安装匹配的 torch/torchaudio，再运行 pip install -e '.[tts]'。"
            ) from exc
        self._torch = torch
        device = self.settings.device
        if device == "auto":
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
        if device == "cuda":
            device = "cuda:0"
        if not re.fullmatch(r"cpu|cuda:\d+", device):
            raise EngineError("当前支持 VOICEPQR_DEVICE=auto/cpu/cuda:0（或其他 CUDA 序号）。")
        if device.startswith("cuda") and not torch.cuda.is_available():
            raise EngineError(
                "未检测到 CUDA。请检查驱动和 PyTorch GPU 版本，或选择 CPU（速度较慢）。"
            )
        dtype_name = self.settings.dtype
        if dtype_name == "auto":
            if device == "cpu":
                dtype_name = "float32"
            else:
                # Query BF16 support on the selected GPU, rather than always GPU 0.
                with torch.cuda.device(device):
                    dtype_name = "bfloat16" if torch.cuda.is_bf16_supported() else "float16"
        if device == "cpu" and dtype_name != "float32":
            raise EngineError("CPU 路径请使用 VOICEPQR_DTYPE=auto 或 float32。")
        if self.settings.attention == "flash_attention_2" and device == "cpu":
            raise EngineError("CPU 不支持 FlashAttention2，请使用默认 sdpa。")
        model_path = Path(self.settings.model_id).expanduser()
        if not model_path.is_dir():
            if not self.settings.model_id.endswith("-Base"):
                raise EngineError(
                    "声音克隆必须选择 Qwen3-TTS 的 Base 模型，不能使用 CustomVoice/VoiceDesign。"
                )
            from huggingface_hub import snapshot_download

            model_path = Path(
                snapshot_download(
                    repo_id=self.settings.model_id,
                    revision=self.settings.model_revision,
                )
            )
            self._resolved_revision = model_path.name
        else:
            # Download commands optionally write the exact source revision locally.
            receipt = model_path / "voicepqr-model.json"
            if receipt.exists():
                import json

                try:
                    self._resolved_revision = json.loads(receipt.read_text("utf-8")).get("revision")
                except (OSError, ValueError):
                    pass
        self._model = Qwen3TTSModel.from_pretrained(
            str(model_path),
            device_map=device,
            dtype=getattr(torch, dtype_name),
            attn_implementation=self.settings.attention,
        )
        self._device, self._dtype = device, dtype_name

    def _prompt(self, reference_path: Path, reference_text: str, reference_hash: str):
        key = hashlib.sha256((reference_hash + "\0" + reference_text).encode()).hexdigest()
        if key in self._prompt_cache:
            self._prompt_cache.move_to_end(key)
            return self._prompt_cache[key]
        samples, sample_rate = sf.read(str(reference_path), dtype="float32")
        prompt = self._model.create_voice_clone_prompt(
            ref_audio=(samples, sample_rate),
            ref_text=reference_text,
            x_vector_only_mode=False,
        )
        self._prompt_cache[key] = prompt
        while len(self._prompt_cache) > 4:
            self._prompt_cache.popitem(last=False)
        return prompt

    def synthesize(
        self,
        *,
        reference_path: Path,
        reference_text: str,
        text: str,
        language: str = "Chinese",
        seed: int = 42,
        temperature: float = 0.9,
        chunk_chars: int = 180,
        pause_ms: int = 220,
        output_path: Path,
        progress: Callable[[float, str], None] = lambda *_: None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> dict:
        if language not in {"Chinese", "English", "Auto"}:
            raise ValueError("语言必须为 Chinese / English / Auto。")
        if not 0 <= seed <= 2147483647 or not 0.5 <= temperature <= 1.0:
            raise ValueError("seed 必须在 0–2147483647，temperature 必须在 0.5–1.0。")
        if not 0 <= pause_ms <= 800:
            raise ValueError("段间停顿必须位于 0–800 ms。")
        clean_text = normalize_text(text)
        if len(clean_text) > self.settings.max_text_chars:
            raise ValueError(f"单个任务最多 {self.settings.max_text_chars} 字符。")
        reference_text = normalize_text(reference_text)
        if not reference_text or len(reference_text) > 2000:
            raise ValueError("请提供与参考录音严格对应的逐字稿（1–2000 字符）。")
        segments = split_text(clean_text, chunk_chars)
        reference_path, output_path = Path(reference_path), Path(output_path)
        if reference_path.resolve() == output_path.resolve():
            raise ValueError("输出路径不能覆盖参考录音。")
        with self._lock:
            try:
                return self._synthesize_locked(
                    reference_path,
                    reference_text,
                    clean_text,
                    segments,
                    language,
                    seed,
                    temperature,
                    chunk_chars,
                    pause_ms,
                    output_path,
                    progress,
                    cancelled,
                )
            except EngineCancelled:
                raise
            except (AudioError, EngineError, ValueError):
                raise
            except Exception as exc:
                if "out of memory" in str(exc).lower():
                    self._prompt_cache.clear()
                    if self._torch is not None and self._torch.cuda.is_available():
                        self._torch.cuda.empty_cache()
                    raise EngineError(
                        "显存不足。请停止其他 GPU 任务、将每段字数改为 120，"
                        "或在 .env 切换 0.6B-Base 模型后重启。"
                    ) from exc
                raise EngineError(
                    "语音模型加载或生成失败。请运行 voicepqr doctor；检查网络、模型目录和依赖版本。"
                    f"错误类型：{type(exc).__name__}。详细原因见服务器日志。"
                ) from exc

    def _synthesize_locked(
        self,
        reference_path,
        reference_text,
        text,
        segments,
        language,
        seed,
        temperature,
        chunk_chars,
        pause_ms,
        output_path,
        progress,
        cancelled,
    ) -> dict:
        def check_cancel() -> None:
            if cancelled():
                raise EngineCancelled("已在安全边界取消任务。")

        check_cancel()
        started = time.perf_counter()
        reference_hash = _sha256(reference_path)
        prompt = None
        if self.settings.backend == "qwen":
            progress(0.02, "正在加载模型；首次运行可能需要下载权重")
            self._load()
            check_cancel()
            progress(0.07, "正在提取参考音色")
            with self._torch.inference_mode():
                prompt = self._prompt(reference_path, reference_text, reference_hash)
        else:
            # Only an explicit test configuration reaches this branch. Never fallback.
            progress(0.07, "工程测试：生成测试音调，不是人声克隆")
        audio_chunks: list[np.ndarray] = []
        segment_report: list[dict] = []
        sample_rate = None
        for index, segment in enumerate(segments):
            check_cancel()
            chunk_seed = (seed + index) % 2147483648
            progress(
                0.1 + 0.82 * index / len(segments), f"正在合成第 {index + 1}/{len(segments)} 段"
            )
            segment_started = time.perf_counter()
            if self.settings.backend == "mock":
                rate = 24000
                axis = np.arange(int(rate * 0.35), dtype=np.float32) / rate
                samples = 0.1 * np.sin(2 * np.pi * 440 * axis)
            else:
                torch = self._torch
                devices = (
                    [int(self._device.split(":")[1])] if self._device.startswith("cuda") else []
                )
                with torch.inference_mode(), torch.random.fork_rng(devices=devices):
                    # Preserve other jobs' RNG state; generation is serialized.
                    torch.random.default_generator.manual_seed(chunk_seed)
                    if devices:
                        with torch.cuda.device(devices[0]):
                            torch.cuda.manual_seed(chunk_seed)
                    wavs, rate = self._model.generate_voice_clone(
                        text=segment,
                        language=language,
                        voice_clone_prompt=prompt,
                        non_streaming_mode=True,
                        do_sample=True,
                        top_k=50,
                        top_p=1.0,
                        temperature=temperature,
                        repetition_penalty=1.05,
                        subtalker_dosample=True,
                        subtalker_top_k=50,
                        subtalker_top_p=1.0,
                        subtalker_temperature=0.9,
                        max_new_tokens=2048,
                    )
                if len(wavs) != 1:
                    raise EngineError("模型返回的音频数量异常。")
                samples = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
                # The 12 Hz codec reaches its 2048-frame budget near 170 s.
                # Avoid silently handing back a likely truncated/runaway segment.
                if len(samples) / rate > 165:
                    raise EngineError(
                        "某段生成异常过长，可能达到模型长度上限。请缩短每段字数重试。"
                    )
            check_cancel()
            rate = int(rate)
            if sample_rate is not None and sample_rate != rate:
                raise EngineError("不同分段的采样率不一致，已停止生成。")
            sample_rate = rate
            audio_chunks.append(samples)
            segment_report.append(
                {
                    "index": index + 1,
                    "text": segment,
                    "seed": chunk_seed,
                    "duration_seconds": round(len(samples) / rate, 3),
                    "elapsed_seconds": round(time.perf_counter() - segment_started, 3),
                }
            )
        progress(0.95, "正在拼接并导出 WAV")
        check_cancel()
        combined = join_audio(audio_chunks, sample_rate, pause_ms)
        output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        partial = output_path.with_name(output_path.name + ".part")
        try:
            sf.write(str(partial), combined, sample_rate, format="WAV", subtype="PCM_16")
            check_cancel()
            os.replace(partial, output_path)
        finally:
            partial.unlink(missing_ok=True)
        elapsed = time.perf_counter() - started
        duration = len(combined) / sample_rate
        versions = {"voicepqr": __version__}
        for package in ("qwen-tts", "torch", "transformers"):
            try:
                versions[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                versions[package] = "not_installed"
        progress(
            1.0, "合成完成" if self.settings.backend == "qwen" else "测试音调生成完成（非人声）"
        )
        return {
            "format_version": 1,
            "backend": self.settings.backend,
            "synthetic_test_signal": self.settings.backend == "mock",
            "model_id": self.settings.model_id,
            "model_revision": self._resolved_revision,
            "device": self._device,
            "dtype": self._dtype,
            "attention": self.settings.attention,
            "versions": versions,
            "text": text,
            "language": language,
            "seed": seed,
            "temperature": temperature,
            "chunk_chars": chunk_chars,
            "pause_ms": pause_ms,
            "reference_sha256": reference_hash,
            "reference_text_sha256": hashlib.sha256(reference_text.encode()).hexdigest(),
            "output_sha256": _sha256(output_path),
            "sample_rate": sample_rate,
            "duration_seconds": round(duration, 3),
            "elapsed_seconds": round(elapsed, 3),
            "real_time_factor": round(elapsed / duration, 4),
            "segments": segment_report,
            "quality_note": "未运行语音识别或声纹相似度评估，请人工核对发音、漏字和音色。",
            "reproducibility_note": "已记录随机种子和版本；不同硬件/算子仍可能产生差异。",
        }

"""Bounded audio decoding, reference checks, and gentle output joins."""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

REFERENCE_RATE = 24000
MAX_REFERENCE_SECONDS = 30.0
MIN_REFERENCE_SECONDS = 3.0


class AudioError(ValueError):
    pass


def _db(value: float) -> float:
    return round(20.0 * math.log10(max(float(value), 1e-8)), 2)


def _read_soundfile(path: Path) -> tuple[np.ndarray, int]:
    info = sf.info(str(path))
    if info.samplerate < 8000 or info.samplerate > 192000:
        raise AudioError("采样率须为 8–192 kHz，推荐 24/44.1/48 kHz。")
    if info.channels not in (1, 2):
        raise AudioError("请使用单声道或双声道录音。")
    if info.duration > MAX_REFERENCE_SECONDS + 0.05:
        raise AudioError("参考录音超过 30 秒。请截取完整的 10–20 秒片段，并同步修改逐字稿。")
    audio, rate = sf.read(
        str(path),
        dtype="float32",
        always_2d=True,
        frames=int((MAX_REFERENCE_SECONDS + 0.1) * info.samplerate),
    )
    return audio, int(rate)


def decode_reference(path: Path) -> tuple[np.ndarray, int]:
    """Decode a local file, never a remote URL; cap decoded time and memory."""
    path = Path(path).resolve(strict=True)
    if path.stat().st_size > 30 * 1024 * 1024:
        raise AudioError("参考音频不能超过 30 MB。")
    try:
        return _read_soundfile(path)
    except AudioError:
        raise
    except (RuntimeError, OSError, sf.LibsndfileError):
        pass
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AudioError("此音频格式需要 FFmpeg。请安装 FFmpeg，或改传 WAV / FLAC 文件。")
    # The input is a local regular file. Disable network protocols in decoders.
    # Decode at most 31 seconds, one extra second to reliably reject long inputs.
    with tempfile.TemporaryDirectory(prefix="voicepqr-decode-") as folder:
        decoded = Path(folder) / "reference.wav"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(path),
            "-vn",
            "-t",
            "31",
            "-ac",
            "1",
            "-ar",
            str(REFERENCE_RATE),
            "-c:a",
            "pcm_f32le",
            "-y",
            str(decoded),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=40)
            return _read_soundfile(decoded)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            raise AudioError("无法解码这段录音。请导出为标准 WAV 或 M4A 后重试。") from exc


def prepare_reference(source: Path, target: Path) -> dict:
    """Inspect original audio before processing, save a minimally processed WAV.

    This is an acoustic heuristic, not ASR, a speaker-verification score or SNR.
    No denoising, time stretching or automatic content trimming is applied.
    """
    audio, rate = decode_reference(source)
    if not audio.size or not np.isfinite(audio).all():
        raise AudioError("音频为空或包含无效采样值。")
    duration = len(audio) / rate
    if duration < MIN_REFERENCE_SECONDS:
        raise AudioError("录音至少需要 3 秒；建议用 10–20 秒完整、自然的人声。")
    original_channels = audio.shape[1]
    # Examine original channels to detect clipping that might disappear on downmix.
    peak = float(np.max(np.abs(audio)))
    clipping = float(np.mean(np.abs(audio) >= 0.999))
    mono = audio.mean(axis=1).astype(np.float32)
    mono -= float(np.mean(mono))
    rms = float(np.sqrt(np.mean(np.square(mono), dtype=np.float64)))
    if rms < 0.0008:
        raise AudioError("录音过于安静或接近无声。请靠近麦克风重新录制。")
    if original_channels == 2 and rms < 0.1 * float(np.sqrt(np.mean(audio**2))):
        raise AudioError("两个声道可能相位相反，合并后人声消失。请导出单声道后重试。")
    frame_len = max(1, int(rate * 0.02))
    frames = mono[: len(mono) // frame_len * frame_len].reshape(-1, frame_len)
    frame_rms = np.sqrt(np.mean(frames**2, axis=1))
    # Relative quiet-frame ratio is clearly labeled; it is not a speech detector.
    quiet_level = max(0.003, float(np.percentile(frame_rms, 90)) * 0.08)
    silence = float(np.mean(frame_rms < quiet_level))
    warnings: list[str] = []
    if clipping > 0.001:
        warnings.append("存在削波/爆音迹象，请降低录音增益重新录制。")
    if _db(rms) < -30:
        warnings.append("人声电平偏低，建议靠近麦克风；不要通过大幅放大底噪来补救。")
    if silence > 0.4:
        warnings.append("安静片段占比较高，建议手动截去长空白，并让逐字稿对应保留内容。")
    if duration < 8:
        warnings.append("参考较短；可以再录一份 10–20 秒的自然讲话进行对比。")
    if duration > 22:
        warnings.append("参考较长；如生成不稳定，请试一份 10–20 秒完整片段。")
    if rate < 16000:
        warnings.append("原始采样率偏低，高频细节可能不足。建议用 24/44.1/48 kHz 录音。")
    if rate != REFERENCE_RATE:
        divisor = math.gcd(rate, REFERENCE_RATE)
        mono = resample_poly(mono, REFERENCE_RATE // divisor, rate // divisor).astype(np.float32)
    # Prevent clipping; do not boost weak/noisy recordings or change their timing.
    new_peak = float(np.max(np.abs(mono)))
    if new_peak > 0.95:
        mono *= 0.95 / new_peak
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sf.write(str(target), mono, REFERENCE_RATE, subtype="PCM_16")
    return {
        "duration_seconds": round(duration, 3),
        "sample_rate": REFERENCE_RATE,
        "original_sample_rate": rate,
        "original_channels": original_channels,
        "peak_dbfs": _db(peak),
        "rms_dbfs": _db(rms),
        "clipping_ratio": round(clipping, 6),
        "silence_ratio": round(silence, 4),
        "warnings": warnings,
        "quality": "check" if warnings else "good",
        "note": "电平和安静帧统计仅作录音提示，不能判断背景音乐、混响、多人声或逐字稿准确性。",
    }


def join_audio(chunks: list[np.ndarray], rate: int, pause_ms: int = 220) -> np.ndarray:
    """Join sentence audio with short edge fades and optional silence, no speed change."""
    if not chunks or rate <= 0:
        raise AudioError("模型没有返回有效音频。")
    if not 0 <= pause_ms <= 800:
        raise ValueError("段间停顿必须位于 0–800 ms。")
    pieces: list[np.ndarray] = []
    for idx, chunk in enumerate(chunks):
        signal = np.asarray(chunk, dtype=np.float32).reshape(-1).copy()
        if signal.size < rate // 20 or not np.isfinite(signal).all():
            raise AudioError("模型返回无效或过短的音频，请缩短文本或重试。")
        if float(np.max(np.abs(signal))) < 1e-5:
            raise AudioError("模型返回了无声音频，请检查参考录音并重试。")
        edge = min(int(rate * 0.004), len(signal) // 4)
        if edge:
            ramp = np.linspace(0, 1, edge, dtype=np.float32)
            signal[:edge] *= ramp
            signal[-edge:] *= ramp[::-1]
        if idx and pause_ms:
            pieces.append(np.zeros(int(rate * pause_ms / 1000), dtype=np.float32))
        pieces.append(signal)
    joined = np.concatenate(pieces)
    peak = float(np.max(np.abs(joined)))
    if peak > 0.97:
        joined *= 0.97 / peak
    return joined

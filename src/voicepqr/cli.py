"""Command line entry points for local use, model download and diagnostics."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import logging
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from . import __version__
from .config import DEFAULT_MODEL, SMALL_MODEL, Settings


def doctor(settings: Settings) -> dict:
    packages = {}
    for package in (
        "voicepqr",
        "qwen-tts",
        "torch",
        "torchaudio",
        "transformers",
        "accelerate",
        "fastapi",
        "numpy",
        "soundfile",
        "huggingface-hub",
    ):
        try:
            packages[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            packages[package] = None
    result = {
        "voicepqr": __version__,
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "packages": packages,
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "sox_available": bool(shutil.which("sox")),
        "model": settings.model_id,
        "device_requested": settings.device,
        "data_directory": str(settings.data_dir),
        "cuda_available": False,
        "gpus": [],
        "warnings": [],
        "ready_for_tts": False,
    }
    if not result["ffmpeg_available"]:
        result["warnings"].append("未安装 FFmpeg：WAV/FLAC 可用，M4A/WebM 等格式可能无法导入。")
    if not result["sox_available"]:
        result["warnings"].append("未找到 SoX 可执行程序；建议安装以满足上游工具链。")
    try:
        import torch

        result["cuda_available"] = torch.cuda.is_available()
        result["pytorch_cuda_build"] = torch.version.cuda
        if torch.cuda.is_available():
            result["gpus"] = [
                {
                    "index": idx,
                    "name": torch.cuda.get_device_name(idx),
                    "total_vram_gib": round(
                        torch.cuda.get_device_properties(idx).total_memory / 2**30, 1
                    ),
                }
                for idx in range(torch.cuda.device_count())
            ]
        else:
            result["warnings"].append("没有可用 CUDA；CPU 路径可尝试，但本项目未保证其速度。")
        import torchaudio  # noqa: F401
        # Some upstream optional-kernel notices print at import time. Keep
        # `doctor --json` a valid JSON stream by routing notices to stderr.
        with redirect_stdout(sys.stderr):
            from qwen_tts import Qwen3TTSModel  # noqa: F401

        result["ready_for_tts"] = True
        if settings.device.startswith("cuda") and not torch.cuda.is_available():
            result["ready_for_tts"] = False
        if packages["torch"] and packages["torchaudio"]:
            if packages["torch"].split("+")[0] != packages["torchaudio"].split("+")[0]:
                result["warnings"].append("torch 与 torchaudio 版本不一致，请重装匹配版本。")
                result["ready_for_tts"] = False
    except Exception as exc:
        result["warnings"].append(f"真实引擎导入未通过：{type(exc).__name__}: {exc}")
    result["note"] = "诊断不会下载或加载权重；ready_for_tts 不代表已完成真实音频生成。"
    return result


def download_model(args, settings: Settings) -> int:
    # This explicit command downloads only public model files. It never reads
    # the audio/profile store. A previous --activate must not block switching models.
    os.environ["HF_HUB_OFFLINE"] = "0"
    os.environ["TRANSFORMERS_OFFLINE"] = "0"
    model_id = DEFAULT_MODEL if args.size == "1.7B" else SMALL_MODEL
    output = Path(args.output or f"models/qwen3-tts-{args.size.lower()}").expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    revision = args.revision or settings.model_revision
    if args.source == "huggingface":
        from huggingface_hub import HfApi, snapshot_download

        resolved_revision = HfApi().model_info(model_id, revision=revision).sha
        snapshot_download(repo_id=model_id, revision=resolved_revision, local_dir=str(output))
    else:
        try:
            from modelscope import snapshot_download
        except ImportError as exc:
            raise RuntimeError(
                "请先在同一虚拟环境运行：python -m pip install -e '.[modelscope]'"
            ) from exc
        snapshot_download(model_id=model_id, revision=revision or "master", local_dir=str(output))
        resolved_revision = revision  # Do not invent a resolved commit for an unpinned download.
    receipt = {
        "model_id": model_id,
        "source": args.source,
        "revision": resolved_revision,
        "note": "请保留完整目录（含 speech_tokenizer）；不要提交到 Git。",
    }
    (output / "voicepqr-model.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), "utf-8"
    )
    if args.activate:
        from dotenv import set_key

        env_path = Path.cwd() / ".env"
        for key, value in {
            "VOICEPQR_MODEL": str(output),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "DO_NOT_TRACK": "1",
            "GRADIO_ANALYTICS_ENABLED": "False",
        }.items():
            set_key(str(env_path), key, value)
        print(f"模型已下载并设为本地离线模型：{output}\n已更新 {env_path}，其他配置保留。")
    else:
        print(f"模型已下载：{output}\n在 .env 设置：VOICEPQR_MODEL={output}")
    return 0


def run_synthesis(args, settings: Settings) -> int:
    from .audio import prepare_reference
    from .engine import VoiceEngine

    reference = Path(args.reference).expanduser().resolve(strict=True)
    transcript_file = Path(args.transcript_file).expanduser().resolve(strict=True)
    text_file = Path(args.text_file).expanduser().resolve(strict=True)
    output = Path(args.output).expanduser().resolve()
    metadata_path = output.with_suffix(".json")
    if output.suffix.lower() != ".wav":
        raise ValueError("--output 必须为 .wav 文件。")
    if {reference, transcript_file, text_file} & {output, metadata_path}:
        raise ValueError("输出路径不能覆盖参考音频、逐字稿或输入文本。")
    if not args.overwrite and (output.exists() or metadata_path.exists()):
        raise ValueError("输出 WAV 或 JSON 已存在。请换名，或明确使用 --overwrite。")
    transcript = transcript_file.read_text("utf-8-sig").strip()
    text = text_file.read_text("utf-8-sig").strip()
    settings.ensure_directories()
    with tempfile.TemporaryDirectory(dir=settings.data_dir / "tmp") as folder:
        canonical = Path(folder) / "reference.wav"
        report = prepare_reference(reference, canonical)
        for warning in report["warnings"]:
            print("录音建议：" + warning, file=sys.stderr)
        manifest = VoiceEngine(settings).synthesize(
            reference_path=canonical,
            reference_text=transcript,
            text=text,
            language=args.language,
            seed=args.seed,
            temperature=args.temperature,
            chunk_chars=args.chunk_chars,
            pause_ms=args.pause_ms,
            output_path=output,
            progress=lambda p, stage: print(f"{p:5.0%}  {stage}", file=sys.stderr),
        )
        manifest["reference_audio_report"] = report
    temporary = metadata_path.with_name(metadata_path.name + ".part")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    os.replace(temporary, metadata_path)
    print(f"已生成：{output}\n参数记录：{metadata_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="voicepqr", description="VoicePQR · 我的声音工作室")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="启动本地网页（默认 http://127.0.0.1:7860）")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    check = sub.add_parser("doctor", help="检查依赖和 GPU，不下载模型")
    check.add_argument("--json", action="store_true")
    download = sub.add_parser("download", help="预先下载完整 Base 模型")
    download.add_argument("--size", choices=("1.7B", "0.6B"), default="1.7B")
    download.add_argument("--source", choices=("huggingface", "modelscope"), default="huggingface")
    download.add_argument("--output", help="本地目录；默认根据 1.7B/0.6B 分别命名")
    download.add_argument("--revision", help="固定模型版本（Hugging Face 可用完整 commit SHA）")
    download.add_argument(
        "--activate", action="store_true", help="下载成功后设置 .env 为此本地模型并启用离线运行"
    )
    synthesis = sub.add_parser("synthesize", help="命令行用参考录音合成文本")
    synthesis.add_argument("--reference", required=True)
    synthesis.add_argument("--transcript-file", required=True)
    synthesis.add_argument("--text-file", required=True)
    synthesis.add_argument("--output", required=True)
    synthesis.add_argument("--language", choices=("Chinese", "English", "Auto"), default="Chinese")
    synthesis.add_argument("--seed", type=int, default=42)
    synthesis.add_argument("--temperature", type=float, default=0.9)
    synthesis.add_argument("--chunk-chars", type=int, choices=(120, 180, 240), default=180)
    synthesis.add_argument("--pause-ms", type=int, default=220)
    synthesis.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings.from_env()
        if args.command == "doctor":
            report = doctor(settings)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print("VoicePQR 环境诊断\n" + json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ready_for_tts"] else 1
        if args.command == "download":
            return download_model(args, settings)
        if args.command == "synthesize":
            return run_synthesis(args, settings)
        if args.host is not None:
            settings.host = args.host
        if args.port is not None:
            if not 1 <= args.port <= 65535:
                raise ValueError("端口必须位于 1–65535。")
            settings.port = args.port
        settings.validate_bind_security()
        import uvicorn

        from .web import create_app

        print(f"打开浏览器：http://{settings.host}:{settings.port}")
        uvicorn.run(
            create_app(settings),
            host=settings.host,
            port=settings.port,
            workers=1,
            proxy_headers=False,
            log_level="info",
        )
        return 0
    except KeyboardInterrupt:
        print("已停止。", file=sys.stderr)
        return 130
    except Exception as exc:
        logging.exception("操作失败")
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1

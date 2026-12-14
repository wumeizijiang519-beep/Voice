"""Configuration. No model imports or downloads take place here."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
SMALL_MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("VOICEPQR_DATA_DIR", "data")))
    model_id: str = field(default_factory=lambda: _env("VOICEPQR_MODEL", DEFAULT_MODEL))
    model_revision: str | None = field(
        default_factory=lambda: os.getenv("VOICEPQR_MODEL_REVISION") or None
    )
    device: str = field(default_factory=lambda: _env("VOICEPQR_DEVICE", "auto"))
    dtype: str = field(default_factory=lambda: _env("VOICEPQR_DTYPE", "auto"))
    attention: str = field(default_factory=lambda: _env("VOICEPQR_ATTENTION", "sdpa"))
    backend: str = field(default_factory=lambda: _env("VOICEPQR_BACKEND", "qwen"))
    host: str = field(default_factory=lambda: _env("VOICEPQR_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("VOICEPQR_PORT", "7860")))
    api_token: str | None = field(default_factory=lambda: os.getenv("VOICEPQR_API_TOKEN") or None)
    max_upload_mb: int = 30
    max_text_chars: int = 5000
    max_queue: int = 8

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        self.model_id = self.model_id.strip()
        if not self.model_id:
            raise ValueError("VOICEPQR_MODEL 不能为空。")
        if self.backend not in {"qwen", "mock"}:
            raise ValueError("backend 必须为 qwen；mock 仅用于工程测试。")
        if self.dtype not in {"auto", "bfloat16", "float16", "float32"}:
            raise ValueError("dtype 必须为 auto/bfloat16/float16/float32。")
        if self.attention not in {"sdpa", "eager", "flash_attention_2"}:
            raise ValueError("attention 必须为 sdpa/eager/flash_attention_2。")
        if not 1 <= self.port <= 65535:
            raise ValueError("端口必须位于 1–65535。")

    @classmethod
    def from_env(cls) -> Settings:
        from dotenv import load_dotenv

        load_dotenv(Path.cwd() / ".env", override=False)
        return cls()

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in ("profiles", "jobs", "tmp"):
            (self.data_dir / name).mkdir(exist_ok=True, mode=0o700)

    def validate_bind_security(self) -> None:
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            if not self.api_token or len(self.api_token) < 24:
                raise ValueError(
                    "监听非本机地址前，请设置至少 24 字符的 VOICEPQR_API_TOKEN。"
                    "远程使用优先采用 SSH 端口转发，服务保持 127.0.0.1。"
                )

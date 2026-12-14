"""The local web application and its authenticated JSON/audio API."""

from __future__ import annotations

import hmac
import ipaddress
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .audio import AudioError, prepare_reference
from .config import Settings
from .engine import VoiceEngine
from .jobs import JobManager, ProfileInUseError, QueueFullError
from .storage import FileStore, ProfileLimitReached, RecordNotFound, StorageError


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    text: str = Field(min_length=1, max_length=5000)
    language: Literal["Chinese", "English", "Auto"] = "Chinese"
    seed: int = Field(default=42, ge=0, le=2147483647)
    temperature: float = Field(default=0.9, ge=0.5, le=1.0)
    chunk_chars: Literal[120, 180, 240] = 180
    pause_ms: int = Field(default=220, ge=0, le=800)

    @field_validator("text")
    @classmethod
    def meaningful_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("请输入需要合成的文本。")
        return value


class RequestGuardMiddleware:
    """Authenticate before body parsing and limit actual incoming body bytes.

    Local-only servers also validate the Host header against DNS rebinding. A
    configured token permits a remote hostname, with same-origin writes retained.
    Requests without Origin are valid for CLI clients; no wildcard CORS is added.
    """

    def __init__(self, app: ASGIApp, *, token: str | None, max_upload_mb: int):
        self.app = app
        self.token = token
        self.max_body_bytes = (max_upload_mb + 2) * 1024 * 1024

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def protected_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Frame-Options"] = "DENY"
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; "
                    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
                )
                if scope.get("path", "").startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        async def reject(status: int, detail: str) -> None:
            response = JSONResponse({"detail": detail}, status_code=status)
            if status == 401:
                response.headers["WWW-Authenticate"] = "Bearer"
            await response(scope, receive, protected_send)

        headers = Headers(scope=scope)
        host = headers.get("host", "")
        try:
            hostname = (urlsplit("//" + host).hostname or "").lower().rstrip(".")
        except ValueError:
            await reject(400, "无效的 Host 请求头。")
            return
        if not self.token:
            is_local = hostname == "localhost"
            try:
                is_local = is_local or ipaddress.ip_address(hostname).is_loopback
            except ValueError:
                pass
            if not is_local:
                await reject(
                    400, "请通过 localhost 或 127.0.0.1 访问本地服务。远程访问需要设置 API 密钥。"
                )
                return

        path = scope.get("path", "")
        private_api = (path == "/api" or path.startswith("/api/")) and path != "/api/health"
        if private_api and self.token:
            authorization = headers.get("authorization", "")
            scheme, _, supplied = authorization.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(
                supplied.encode("utf-8"), self.token.encode("utf-8")
            ):
                await reject(401, "请输入正确的访问密钥。")
                return

        if private_api and scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            origin = headers.get("origin")
            if origin is not None:
                try:
                    parsed = urlsplit(origin)
                    valid = (
                        parsed.scheme in {"http", "https"}
                        and parsed.netloc.lower() == host.lower()
                        and parsed.username is None
                        and parsed.password is None
                        and parsed.path in {"", "/"}
                        and not parsed.query
                        and not parsed.fragment
                    )
                except ValueError:
                    valid = False
                if not valid:
                    await reject(403, "已阻止跨站请求，请从本服务的网页操作。")
                    return

        content_length = headers.get("content-length")
        if content_length is not None:
            try:
                size = int(content_length)
                if size < 0:
                    raise ValueError
            except ValueError:
                await reject(400, "无效的 Content-Length 请求头。")
                return
            if size > self.max_body_bytes:
                await reject(413, "上传文件过大，请先截取一段较短的参考录音。")
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    # This is raised while FastAPI/Starlette reads the body, so
                    # its normal exception handler can return a clean 413.
                    raise HTTPException(413, "上传文件过大，请先截取一段较短的参考录音。")
            return message

        await self.app(scope, limited_receive, protected_send)


def _copy_upload(upload: UploadFile, destination: Path, maximum: int) -> None:
    total = 0
    with destination.open("wb") as output:
        while data := upload.file.read(1024 * 1024):
            total += len(data)
            if total > maximum:
                raise HTTPException(413, "音频文件超过上传限制，请先截取或压缩录音。")
            output.write(data)
    if total == 0:
        raise HTTPException(422, "上传的音频文件为空。")


def create_app(settings: Settings | None = None, engine: VoiceEngine | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate_bind_security()
    settings.ensure_directories()
    store = FileStore(settings.data_dir)
    engine = engine if engine is not None else VoiceEngine(settings)
    manager = JobManager(settings, store, engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await run_in_threadpool(manager.start)
        try:
            yield
        finally:
            await run_in_threadpool(manager.stop)

    app = FastAPI(
        title="VoicePQR",
        description="个人声音克隆工作台。音色、文本与输出存储在运行本服务的电脑上。",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.jobs = manager
    app.state.engine = engine
    app.add_middleware(
        RequestGuardMiddleware,
        token=settings.api_token,
        max_upload_mb=settings.max_upload_mb,
    )

    @app.exception_handler(RecordNotFound)
    async def missing_record_handler(request: Any, exc: RecordNotFound):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(StorageError)
    async def storage_error_handler(request: Any, exc: StorageError):
        status = 409 if isinstance(exc, ProfileLimitReached) else 500
        return JSONResponse({"detail": str(exc)}, status_code=status)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "backend": settings.backend,
            "model_id": settings.model_id,
            "device": settings.device,
            "model_loaded": bool(engine.loaded),
            "queue_size": manager.queue_size,
            "auth_required": bool(settings.api_token),
            "max_text_chars": settings.max_text_chars,
            "upload_max_mb": settings.max_upload_mb,
        }

    @app.get("/api/profiles")
    def profiles() -> dict[str, Any]:
        return {"profiles": store.list_profiles()}

    @app.post("/api/profiles", status_code=201)
    async def create_profile(
        audio: Annotated[UploadFile, File(description="3–30 秒的单人清晰录音")],
        name: Annotated[str, Form(min_length=1, max_length=80)],
        transcript: Annotated[str, Form(min_length=1, max_length=2000)],
    ) -> dict[str, Any]:
        name = " ".join(name.strip().split())
        transcript = transcript.strip()
        if not name or not transcript or len(transcript) > 2000:
            await audio.close()
            raise HTTPException(422, "请填写音色名称和录音的准确逐字稿。")
        # A random basename and short, whitelisted suffix are the only filename
        # information that reaches the filesystem. The decoder validates content.
        extension = Path(audio.filename or "audio.wav").suffix.lower()
        if extension not in {
            ".wav",
            ".flac",
            ".mp3",
            ".m4a",
            ".aac",
            ".ogg",
            ".webm",
            ".opus",
            ".mp4",
        }:
            extension = ".audio"
        with tempfile.NamedTemporaryFile(
            prefix="upload-", suffix=extension, dir=store.tmp_dir, delete=False
        ) as stream:
            source = Path(stream.name)
        prepared = source.with_name(source.name + ".prepared.wav")
        try:
            await run_in_threadpool(
                _copy_upload, audio, source, settings.max_upload_mb * 1024 * 1024
            )
            report = await run_in_threadpool(prepare_reference, source, prepared)
            return await run_in_threadpool(
                store.create_profile,
                name=name,
                transcript=transcript,
                audio_report=report,
                prepared_audio=prepared,
            )
        except AudioError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            await audio.close()
            source.unlink(missing_ok=True)
            prepared.unlink(missing_ok=True)

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(profile_id: str) -> dict[str, bool]:
        try:
            manager.delete_profile(profile_id)
        except ProfileInUseError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.get("/api/profiles/{profile_id}/audio")
    def profile_audio(profile_id: str):
        return FileResponse(store.profile_audio_path(profile_id), media_type="audio/wav")

    @app.post("/api/jobs", status_code=202)
    def create_job(payload: JobRequest) -> dict[str, Any]:
        if len(payload.text) > settings.max_text_chars:
            raise HTTPException(422, f"每次最多输入 {settings.max_text_chars} 个字符。")
        try:
            return manager.submit(payload.model_dump())
        except QueueFullError as exc:
            raise HTTPException(429, str(exc), headers={"Retry-After": "5"}) from exc

    @app.get("/api/jobs")
    def jobs(limit: Annotated[int, Query(ge=1, le=100)] = 100) -> dict[str, Any]:
        return {"jobs": store.list_jobs(limit=limit)}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        return store.get_job(job_id)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        return manager.cancel(job_id)

    @app.get("/api/jobs/{job_id}/audio")
    def job_audio(job_id: str):
        record = store.get_job(job_id)
        if record["status"] != "completed":
            raise HTTPException(409, "任务尚未成功完成，暂无可下载音频。")
        path = store.job_audio_path(job_id)
        if not path.is_file():
            raise HTTPException(404, "生成音频已不存在。")
        return FileResponse(path, media_type="audio/wav", filename=f"voicepqr-{job_id[:8]}.wav")

    @app.get("/api/jobs/{job_id}/metadata")
    def job_metadata(job_id: str):
        record = store.get_job(job_id)
        if record["status"] != "completed":
            raise HTTPException(409, "任务尚未成功完成，暂无生成参数文件。")
        path = store.job_metadata_path(job_id)
        if not path.is_file():
            raise HTTPException(404, "生成参数文件已不存在。")
        return FileResponse(
            path, media_type="application/json", filename=f"voicepqr-{job_id[:8]}.json"
        )

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir, check_dir=False), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        path = static_dir / "index.html"
        if not path.is_file():
            raise HTTPException(503, "网页文件尚未安装，请重新安装 VoicePQR。")
        return FileResponse(path, media_type="text/html")

    return app

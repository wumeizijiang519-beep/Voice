"""Small, atomic, local-only storage for voice profiles and synthesis jobs.

The database contains plain JSON and WAV files; there are no executable prompt
pickles. User-supplied names are display text and are never used as paths.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

log = logging.getLogger(__name__)
_ID = re.compile(r"\A[a-f0-9]{32}\Z")
_ACTIVE = frozenset({"queued", "running"})


class StorageError(RuntimeError):
    """A local record could not be read or saved."""


class RecordNotFound(StorageError):
    """An identifier is invalid or its record is absent."""


class ProfileLimitReached(StorageError):
    """The local voice profile limit has been reached."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid4().hex


def validate_id(value: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise RecordNotFound("未找到这条记录。")
    return value


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    """Replace a record atomically; never leave a half-written JSON document."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class FileStore:
    """A single-process store, with thread-safe methods and a process lease.

    The lease is acquired by JobManager.start(), so accidentally launching two
    servers (or multiple Uvicorn workers) against one data directory fails early.
    """

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir).expanduser().resolve()
        self.profiles_dir = self.root / "profiles"
        self.jobs_dir = self.root / "jobs"
        self.tmp_dir = self.root / "tmp"
        self._lock = threading.RLock()
        self._lease: BinaryIO | None = None
        for directory in (self.root, self.profiles_dir, self.jobs_dir, self.tmp_dir):
            directory.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            # A private data directory also protects transcriptions and results.
            self.root.chmod(0o700)

    def acquire_process_lease(self) -> None:
        with self._lock:
            if self._lease is not None:
                return
            stream = (self.root / "server.lock").open("a+b")
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0, os.SEEK_END)
                    if stream.tell() == 0:
                        stream.write(b"0")
                        stream.flush()
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, BlockingIOError) as exc:
                stream.close()
                raise StorageError(
                    "这个数据目录已被另一个 VoicePQR 服务使用。请关闭旧服务，"
                    "并保持 Uvicorn workers=1，或改用不同的数据目录。"
                ) from exc
            self._lease = stream

    def release_process_lease(self) -> None:
        with self._lock:
            if self._lease is None:
                return
            stream = self._lease
            self._lease = None
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()

    def _directory(self, parent: Path, identifier: str) -> Path:
        validate_id(identifier)
        directory = parent / identifier
        # Reject a manually substituted symlink as well as path traversal.
        if directory.is_symlink() or directory.resolve().parent != parent.resolve():
            raise RecordNotFound("未找到这条记录。")
        return directory

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        if path.is_symlink():
            raise RecordNotFound("未找到这条记录。")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RecordNotFound("未找到这条记录。") from exc
        except (OSError, ValueError) as exc:
            raise StorageError("本地记录读取失败，请检查数据目录或备份。") from exc
        if not isinstance(value, dict):
            raise StorageError("本地记录格式损坏，请检查数据目录或备份。")
        return value

    def _list(self, parent: Path, filename: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        with self._lock:
            for child in parent.iterdir():
                if not child.is_dir() or child.is_symlink() or not _ID.fullmatch(child.name):
                    continue
                try:
                    record = self._read(child / filename)
                    if record.get("id") != child.name:
                        raise StorageError("记录 ID 与目录不一致。")
                    records.append(record)
                except StorageError:
                    # One damaged record should not hide every usable recording.
                    log.warning("Skipping an unreadable %s record: %s", filename, child.name)
        return sorted(
            records, key=lambda row: (str(row.get("created_at", "")), row["id"]), reverse=True
        )

    def list_profiles(self) -> list[dict[str, Any]]:
        return self._list(self.profiles_dir, "profile.json")

    def get_profile(self, identifier: str) -> dict[str, Any]:
        with self._lock:
            record = self._read(self._directory(self.profiles_dir, identifier) / "profile.json")
            if record.get("id") != identifier:
                raise StorageError("音色记录 ID 不一致。")
            return record

    def create_profile(
        self,
        *,
        name: str,
        transcript: str,
        audio_report: dict[str, Any],
        prepared_audio: Path,
    ) -> dict[str, Any]:
        with self._lock:
            if len(self.list_profiles()) >= 32:
                raise ProfileLimitReached("最多保存 32 个音色，请先删除不再使用的音色。")
            identifier = new_id()
            directory = self._directory(self.profiles_dir, identifier)
            directory.mkdir()
            record = {
                "id": identifier,
                "name": name,
                "transcript": transcript,
                "created_at": utc_now(),
                "audio": audio_report,
            }
            try:
                os.replace(prepared_audio, directory / "reference.wav")
                atomic_json(directory / "profile.json", record)
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
            return record

    def delete_profile(self, identifier: str) -> None:
        with self._lock:
            self.get_profile(identifier)
            shutil.rmtree(self._directory(self.profiles_dir, identifier))

    def profile_audio_path(self, identifier: str) -> Path:
        with self._lock:
            self.get_profile(identifier)
            path = self._directory(self.profiles_dir, identifier) / "reference.wav"
            if not path.is_file() or path.is_symlink():
                raise RecordNotFound("这个音色的参考音频已不存在。")
            return path

    def create_job(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            directory = self._directory(self.jobs_dir, record["id"])
            directory.mkdir()
            try:
                atomic_json(directory / "job.json", record)
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
            return dict(record)

    def get_job(self, identifier: str) -> dict[str, Any]:
        with self._lock:
            record = self._read(self._directory(self.jobs_dir, identifier) / "job.json")
            if record.get("id") != identifier:
                raise StorageError("任务记录 ID 不一致。")
            return record

    def update_job(self, identifier: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            record = self.get_job(identifier)
            if "id" in changes and changes["id"] != identifier:
                raise StorageError("不能更改任务 ID。")
            record.update(changes)
            atomic_json(self._directory(self.jobs_dir, identifier) / "job.json", record)
            return record

    def list_jobs(self, limit: int | None = None) -> list[dict[str, Any]]:
        records = self._list(self.jobs_dir, "job.json")
        return records if limit is None else records[:limit]

    def job_audio_path(self, identifier: str) -> Path:
        self.get_job(identifier)
        path = self._directory(self.jobs_dir, identifier) / "audio.wav"
        if path.is_symlink():
            raise RecordNotFound("未找到任务音频。")
        return path

    def job_metadata_path(self, identifier: str) -> Path:
        self.get_job(identifier)
        path = self._directory(self.jobs_dir, identifier) / "metadata.json"
        if path.is_symlink():
            raise RecordNotFound("未找到任务参数。")
        return path

    def write_metadata(self, identifier: str, metadata: dict[str, Any]) -> None:
        with self._lock:
            atomic_json(self.job_metadata_path(identifier), metadata)

    def mark_interrupted(self) -> None:
        with self._lock:
            for record in self.list_jobs():
                if record.get("status") in _ACTIVE:
                    self.update_job(
                        record["id"],
                        status="failed",
                        stage="服务中断",
                        finished_at=utc_now(),
                        error="上次服务退出时任务尚未完成，请重新生成。",
                    )
                    self.job_audio_path(record["id"]).unlink(missing_ok=True)
                    self.job_metadata_path(record["id"]).unlink(missing_ok=True)

    def prune_jobs(self, keep: int = 100) -> None:
        """Keep recent history and every active job; remove only old final results."""
        with self._lock:
            for record in self.list_jobs()[keep:]:
                if record.get("status") not in _ACTIVE:
                    shutil.rmtree(self._directory(self.jobs_dir, record["id"]), ignore_errors=True)

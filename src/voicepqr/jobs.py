"""A bounded, single-worker queue: one model, one GPU task at a time."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from typing import Any

from .config import Settings
from .engine import EngineCancelled, VoiceEngine
from .storage import FileStore, new_id, utc_now

log = logging.getLogger(__name__)
_TERMINAL = frozenset({"completed", "failed", "cancelled"})


class QueueFullError(RuntimeError):
    pass


class ProfileInUseError(RuntimeError):
    pass


class JobManager:
    def __init__(self, settings: Settings, store: FileStore, engine: VoiceEngine):
        self.settings = settings
        self.store = store
        self.engine = engine
        self._condition = threading.Condition(threading.RLock())
        self._pending: deque[str] = deque()
        self._cancel_events: dict[str, threading.Event] = {}
        self._current: str | None = None
        self._stopping = False
        self._thread: threading.Thread | None = None

    @property
    def queue_size(self) -> int:
        with self._condition:
            return len(self._pending)

    def start(self) -> None:
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                if self._stopping:
                    raise RuntimeError("上一个语音任务仍在退出，请稍后重新启动服务。")
                return
            self.store.acquire_process_lease()
            try:
                self.store.mark_interrupted()
                self.store.prune_jobs()
                self._stopping = False
                self._thread = threading.Thread(
                    target=self._worker, name="voicepqr-worker", daemon=True
                )
                self._thread.start()
            except Exception:
                self.store.release_process_lease()
                raise

    def stop(self) -> None:
        with self._condition:
            self._stopping = True
            for identifier in tuple(self._pending):
                event = self._cancel_events.get(identifier)
                if event is not None:
                    event.set()
                self.store.update_job(
                    identifier,
                    status="cancelled",
                    stage="服务已停止",
                    cancel_requested=True,
                    finished_at=utc_now(),
                )
                self._cancel_events.pop(identifier, None)
            self._pending.clear()
            if self._current and self._current in self._cancel_events:
                self._cancel_events[self._current].set()
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            # A model call cannot be interrupted mid-kernel. The worker checks the
            # event at chunk boundaries; shutdown itself remains responsive.
            thread.join(timeout=5)
        if thread is None or not thread.is_alive():
            self.store.release_process_lease()
        # If inference is still ending, the worker releases its own lease. Never
        # let a second process enter while it may still be writing output.

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._condition:
            if self._stopping or self._thread is None or not self._thread.is_alive():
                raise QueueFullError("服务正在启动或停止，请稍后重试。")
            if len(self._pending) + int(self._current is not None) >= self.settings.max_queue:
                raise QueueFullError("生成队列已满，请等待一个任务完成后重试。")
            profile = self.store.get_profile(payload["profile_id"])
            self.store.profile_audio_path(profile["id"])
            identifier = new_id()
            record = {
                **payload,
                "id": identifier,
                "profile_name": profile["name"],
                "status": "queued",
                "progress": 0.0,
                "stage": "等待生成",
                "created_at": utc_now(),
                "cancel_requested": False,
                "error": None,
                "audio_url": None,
                "metadata_url": None,
            }
            self.store.create_job(record)
            self._cancel_events[identifier] = threading.Event()
            self._pending.append(identifier)
            self.store.prune_jobs()
            self._condition.notify()
            return record

    def cancel(self, identifier: str) -> dict[str, Any]:
        with self._condition:
            record = self.store.get_job(identifier)
            if record["status"] in _TERMINAL:
                return record
            event = self._cancel_events.get(identifier)
            if event is not None:
                event.set()
            if record["status"] == "queued":
                try:
                    self._pending.remove(identifier)
                except ValueError:
                    pass
                self._cancel_events.pop(identifier, None)
                return self.store.update_job(
                    identifier,
                    status="cancelled",
                    stage="已取消",
                    cancel_requested=True,
                    finished_at=utc_now(),
                )
            return self.store.update_job(
                identifier,
                stage="将在当前语音片段结束后取消",
                cancel_requested=True,
            )

    def delete_profile(self, identifier: str) -> None:
        # submit() shares this lock: profile deletion cannot race a new job.
        with self._condition:
            self.store.get_profile(identifier)
            for job in self.store.list_jobs():
                if job.get("profile_id") == identifier and job.get("status") in {
                    "queued",
                    "running",
                }:
                    raise ProfileInUseError("该音色还有未完成的任务，请先完成或取消任务。")
            self.store.delete_profile(identifier)

    def _worker(self) -> None:
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._pending or self._stopping)
                    if self._stopping:
                        return
                    identifier = self._pending.popleft()
                    self._current = identifier
                    event = self._cancel_events[identifier]
                    self.store.update_job(
                        identifier, status="running", stage="准备模型", started_at=utc_now()
                    )
                try:
                    self._run(identifier, event)
                except Exception:
                    # Persistence failures must not silently kill the worker.
                    log.exception("Unable to finalize synthesis job %s", identifier)
                    try:
                        self.store.update_job(
                            identifier,
                            status="failed",
                            stage="任务保存失败",
                            error="任务保存失败，请检查磁盘空间及数据目录权限。",
                            finished_at=utc_now(),
                        )
                    except Exception:
                        log.exception("Unable to persist failure for job %s", identifier)
                finally:
                    with self._condition:
                        self._current = None
                        self._cancel_events.pop(identifier, None)
                        try:
                            self.store.prune_jobs()
                        except Exception:
                            log.exception("Unable to prune old synthesis history")
        finally:
            self.store.release_process_lease()

    def _run(self, identifier: str, cancel_event: threading.Event) -> None:
        record = self.store.get_job(identifier)
        output_path = self.store.job_audio_path(identifier)
        started = time.monotonic()

        def on_progress(value: float, stage: str) -> None:
            if not math.isfinite(value):
                return
            with self._condition:
                if cancel_event.is_set():
                    return
                self.store.update_job(
                    identifier,
                    progress=round(max(0.0, min(0.999, value)), 4),
                    stage=str(stage)[:240],
                )

        try:
            if cancel_event.is_set():
                raise EngineCancelled("任务已取消")
            profile = self.store.get_profile(record["profile_id"])
            result = self.engine.synthesize(
                reference_path=self.store.profile_audio_path(profile["id"]),
                reference_text=profile["transcript"],
                text=record["text"],
                language=record["language"],
                seed=record["seed"],
                temperature=record["temperature"],
                chunk_chars=record["chunk_chars"],
                pause_ms=record["pause_ms"],
                output_path=output_path,
                progress=on_progress,
                cancelled=cancel_event.is_set,
            )
            if cancel_event.is_set():
                raise EngineCancelled("任务已取消")
            if not output_path.is_file() or output_path.stat().st_size <= 44:
                raise RuntimeError("合成引擎没有生成有效的音频文件，请查看服务日志。")
            metadata = {
                **result,
                "synthetic": True,
                "generator": "VoicePQR",
                "job_id": identifier,
                "created_at": utc_now(),
                "profile_id": profile["id"],
                "profile_name": profile["name"],
                "text": record["text"],
                "language": record["language"],
                "seed": record["seed"],
                "temperature": record["temperature"],
                "chunk_chars": record["chunk_chars"],
                "pause_ms": record["pause_ms"],
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
            with self._condition:
                # A cancel request accepted just as synthesis finished still wins.
                if cancel_event.is_set():
                    raise EngineCancelled("任务已取消")
                self.store.write_metadata(identifier, metadata)
                self.store.update_job(
                    identifier,
                    status="completed",
                    progress=1.0,
                    stage="合成完成",
                    finished_at=utc_now(),
                    duration_seconds=result.get("duration_seconds"),
                    elapsed_seconds=metadata["elapsed_seconds"],
                    audio_url=f"/api/jobs/{identifier}/audio",
                    metadata_url=f"/api/jobs/{identifier}/metadata",
                )
        except Exception as exc:
            output_path.unlink(missing_ok=True)
            self.store.job_metadata_path(identifier).unlink(missing_ok=True)
            with self._condition:
                if isinstance(exc, EngineCancelled) or cancel_event.is_set():
                    self.store.update_job(
                        identifier,
                        status="cancelled",
                        stage="已取消",
                        error=None,
                        cancel_requested=True,
                        finished_at=utc_now(),
                    )
                else:
                    log.exception("Synthesis failed for job %s", identifier)
                    self.store.update_job(
                        identifier,
                        status="failed",
                        stage="生成失败",
                        error=str(exc)[:1200] or "生成失败，请查看服务日志。",
                        finished_at=utc_now(),
                    )

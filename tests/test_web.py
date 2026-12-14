"""Service integration checks with an explicit test-double inference engine.

These checks verify storage, queue behavior and request protections; they make
no claims about real Qwen speech quality or CUDA compatibility.
"""

from __future__ import annotations

import io
import threading
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicepqr.audio import AudioError
from voicepqr.config import Settings
from voicepqr.engine import EngineCancelled
from voicepqr.storage import new_id
from voicepqr.web import create_app


def wav_bytes() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x01\x00" * 2400)
    return stream.getvalue()


def fake_prepare(source: Path, destination: Path):
    data = source.read_bytes()
    if not data.startswith(b"RIFF"):
        raise AudioError("这不是可解码的音频。")
    destination.write_bytes(data)
    return {
        "duration_seconds": 10.0,
        "sample_rate": 24000,
        "peak_dbfs": -3.0,
        "rms_dbfs": -20.0,
        "clipping_ratio": 0.0,
        "silence_ratio": 0.1,
        "warnings": [],
    }


class FakeEngine:
    def __init__(self, *, blocked=False, fail=False):
        self.loaded = False
        self.release = threading.Event()
        if not blocked:
            self.release.set()
        self.fail = fail
        self.calls = 0

    def synthesize(self, **kwargs):
        self.loaded = True
        self.calls += 1
        kwargs["progress"](0.2, "测试引擎：准备片段")
        while not self.release.wait(0.01):
            if kwargs["cancelled"]():
                raise EngineCancelled("已取消")
        if kwargs["cancelled"]():
            raise EngineCancelled("已取消")
        kwargs["output_path"].write_bytes(wav_bytes())
        if self.fail:
            raise RuntimeError("测试模拟的推理失败")
        kwargs["progress"](0.9, "测试引擎：保存音频")
        return {"duration_seconds": 0.1, "sample_rate": 24000, "backend": "test-double"}


@pytest.fixture(autouse=True)
def prepared_audio_stub(monkeypatch):
    monkeypatch.setattr("voicepqr.web.prepare_reference", fake_prepare)


def make_app(tmp_path, *, engine=None, token=None, max_queue=8, max_upload_mb=30):
    return create_app(
        Settings(
            data_dir=tmp_path,
            api_token=token,
            max_queue=max_queue,
            max_upload_mb=max_upload_mb,
        ),
        engine=engine or FakeEngine(),
    )


def add_profile(client, headers=None):
    response = client.post(
        "/api/profiles",
        data={"name": "我的自然声", "transcript": "这是我的参考录音。"},
        files={"audio": ("reference.wav", wav_bytes(), "audio/wav")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, profile_id, headers=None):
    response = client.post(
        "/api/jobs",
        json={"profile_id": profile_id, "text": "你好，这是声音合成测试。"},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return response.json()


def wait_for(client, identifier, statuses, headers=None):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{identifier}", headers=headers)
        assert response.status_code == 200, response.text
        record = response.json()
        if record["status"] in statuses:
            return record
        time.sleep(0.01)
    pytest.fail(f"job {identifier} never reached {statuses}")


def test_complete_upload_synthesis_download_and_persistence(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/health").json()["model_loaded"] is False
        profile = add_profile(client)
        assert client.get(f"/api/profiles/{profile['id']}/audio").content.startswith(b"RIFF")
        job = submit(client, profile["id"])
        complete = wait_for(client, job["id"], {"completed"})
        assert complete["progress"] == 1.0
        assert client.get(complete["audio_url"]).content.startswith(b"RIFF")
        manifest = client.get(complete["metadata_url"]).json()
        assert manifest["synthetic"] is True
        assert manifest["backend"] == "test-double"
        assert manifest["profile_id"] == profile["id"]
        assert manifest["temperature"] == 0.9
        assert "reference_path" not in manifest
        assert client.get("/api/health").json()["model_loaded"] is True
    with TestClient(make_app(tmp_path), base_url="http://localhost") as client:
        assert client.get("/api/profiles").json()["profiles"][0]["id"] == profile["id"]
        assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "completed"


def test_failed_audio_upload_leaves_no_profile_or_temporary_file(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(
            "/api/profiles",
            data={"name": "bad", "transcript": "有文字"},
            files={"audio": ("../../escape.wav", b"not audio", "audio/wav")},
        )
        assert response.status_code == 422
        assert client.get("/api/profiles").json() == {"profiles": []}
        assert list(app.state.store.tmp_dir.iterdir()) == []
        assert not (tmp_path.parent / "escape.wav").exists()


def test_auth_covers_metadata_audio_profiles_and_jobs(tmp_path):
    secret = "a-test-token-only"
    auth = {"Authorization": f"Bearer {secret}"}
    with TestClient(make_app(tmp_path, token=secret), base_url="http://localhost") as client:
        assert client.get("/api/health").json()["auth_required"] is True
        assert client.get("/api/profiles").status_code == 401
        profile = add_profile(client, auth)
        job = submit(client, profile["id"], auth)
        complete = wait_for(client, job["id"], {"completed"}, auth)
        for path in (
            "/api/profiles",
            "/api/jobs",
            f"/api/jobs/{job['id']}",
            f"/api/profiles/{profile['id']}/audio",
            complete["audio_url"],
            complete["metadata_url"],
        ):
            assert client.get(path).status_code == 401
            assert client.get(path, headers=auth).status_code == 200
        assert (
            client.get("/api/profiles", headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )


def test_auth_happens_before_reading_an_upload(tmp_path):
    consumed = []

    def body():
        consumed.append(True)
        yield b"content"

    with TestClient(make_app(tmp_path, token="secret"), base_url="http://localhost") as client:
        response = client.post(
            "/api/profiles", content=body(), headers={"Content-Type": "application/octet-stream"}
        )
        assert response.status_code == 401
        assert not consumed


def test_cross_origin_writes_blocked_but_cli_and_same_origin_work(tmp_path):
    with TestClient(make_app(tmp_path), base_url="http://localhost") as client:
        for origin in (
            "https://evil.example",
            "null",
            "http://localhost.evil.example",
            "http://localhost:9988",
        ):
            response = client.post("/api/jobs", json={}, headers={"Origin": origin})
            assert response.status_code == 403
        profile = add_profile(client, {"Origin": "http://localhost"})
        submit(client, profile["id"])


def test_local_host_validation_blocks_dns_rebinding(tmp_path):
    with TestClient(make_app(tmp_path), base_url="http://localhost") as client:
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
        assert client.get("/api/health", headers={"Host": "127.0.0.1:7860"}).status_code == 200


def test_large_content_length_rejected_before_parsing(tmp_path):
    with TestClient(make_app(tmp_path, max_upload_mb=1), base_url="http://localhost") as client:
        response = client.post(
            "/api/profiles", content=b"x", headers={"Content-Length": str(4 * 1024 * 1024)}
        )
        assert response.status_code == 413


def test_chunked_body_without_content_length_is_still_bounded(tmp_path):
    def chunks():
        for _ in range(4):
            yield b" " * (1024 * 1024)

    with TestClient(make_app(tmp_path, max_upload_mb=1), base_url="http://localhost") as client:
        response = client.post(
            "/api/jobs", content=chunks(), headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 413


def test_cancel_and_profile_deletion_do_not_race_active_jobs(tmp_path):
    engine = FakeEngine(blocked=True)
    with TestClient(make_app(tmp_path, engine=engine), base_url="http://localhost") as client:
        profile = add_profile(client)
        first = submit(client, profile["id"])
        wait_for(client, first["id"], {"running"})
        second = submit(client, profile["id"])
        assert client.delete(f"/api/profiles/{profile['id']}").status_code == 409
        cancelled = client.post(f"/api/jobs/{second['id']}/cancel").json()
        assert cancelled["status"] == "cancelled"
        assert client.get(f"/api/jobs/{second['id']}/audio").status_code == 409
        client.post(f"/api/jobs/{first['id']}/cancel")
        wait_for(client, first["id"], {"cancelled"})
        assert client.delete(f"/api/profiles/{profile['id']}").status_code == 200
        assert engine.calls == 1


def test_queue_has_a_hard_outstanding_job_bound(tmp_path):
    engine = FakeEngine(blocked=True)
    with TestClient(
        make_app(tmp_path, engine=engine, max_queue=1), base_url="http://localhost"
    ) as client:
        profile = add_profile(client)
        first = submit(client, profile["id"])
        response = client.post("/api/jobs", json={"profile_id": profile["id"], "text": "第二条"})
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "5"
        client.post(f"/api/jobs/{first['id']}/cancel")
        wait_for(client, first["id"], {"cancelled"})


def test_inference_failure_removes_partial_audio_and_is_reported(tmp_path):
    app = make_app(tmp_path, engine=FakeEngine(fail=True))
    with TestClient(app, base_url="http://localhost") as client:
        profile = add_profile(client)
        first = submit(client, profile["id"])
        failed = wait_for(client, first["id"], {"failed"})
        assert "推理失败" in failed["error"]
        assert not app.state.store.job_audio_path(first["id"]).exists()
        assert client.get(f"/api/jobs/{first['id']}/audio").status_code == 409
        second = submit(client, profile["id"])
        wait_for(client, second["id"], {"failed"})


def test_input_validation_and_unknown_records(tmp_path):
    with TestClient(make_app(tmp_path), base_url="http://localhost") as client:
        missing = new_id()
        assert client.get(f"/api/jobs/{missing}").status_code == 404
        assert (
            client.post("/api/jobs", json={"profile_id": missing, "text": "你好"}).status_code
            == 404
        )
        for body in (
            {"profile_id": missing, "text": " "},
            {"profile_id": missing, "text": "a" * 5001},
            {"profile_id": missing, "text": "你好", "model_id": "untrusted/model"},
            {"profile_id": "../../etc/passwd", "text": "你好"},
            {"profile_id": missing, "text": "你好", "temperature": float("inf")},
            {"profile_id": missing, "text": "你好", "seed": -1},
        ):
            # httpx refuses non-finite JSON, so use a large finite out-of-range value.
            if body.get("temperature") == float("inf"):
                body["temperature"] = 99.0
            assert client.post("/api/jobs", json=body).status_code == 422


def test_restart_reports_interrupted_job_instead_of_resuming_silently(tmp_path):
    app = make_app(tmp_path)
    identifier = new_id()
    app.state.store.create_job({"id": identifier, "created_at": "2026", "status": "running"})
    app.state.store.job_audio_path(identifier).write_bytes(b"unfinished")
    with TestClient(app, base_url="http://localhost") as client:
        record = client.get(f"/api/jobs/{identifier}").json()
        assert record["status"] == "failed"
        assert "上次服务退出" in record["error"]
        assert not app.state.store.job_audio_path(identifier).exists()

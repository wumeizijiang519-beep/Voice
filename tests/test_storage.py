import pytest

from voicepqr.storage import (
    FileStore,
    RecordNotFound,
    StorageError,
    atomic_json,
    new_id,
    validate_id,
)


@pytest.mark.parametrize("identifier", ["../escape", "a" * 31, "a" * 33, "A" * 32, "", "abc/def"])
def test_identifiers_cannot_be_filesystem_paths(identifier):
    with pytest.raises(RecordNotFound):
        validate_id(identifier)


def test_profile_names_stay_display_text(tmp_path):
    store = FileStore(tmp_path / "data")
    source = store.tmp_dir / "recording.wav"
    source.write_bytes(b"test audio")
    profile = store.create_profile(
        name="../not-a-path",
        transcript="这是参考录音。",
        audio_report={"warnings": []},
        prepared_audio=source,
    )
    assert profile["name"] == "../not-a-path"
    assert store.profile_audio_path(profile["id"]).read_bytes() == b"test audio"
    assert not source.exists()
    assert not (tmp_path / "not-a-path").exists()
    assert store.get_profile(profile["id"]) == profile
    store.delete_profile(profile["id"])
    with pytest.raises(RecordNotFound):
        store.get_profile(profile["id"])


def test_failed_atomic_write_preserves_previous_record(tmp_path, monkeypatch):
    path = tmp_path / "record.json"
    atomic_json(path, {"complete": "old"})
    before = path.read_bytes()

    def fail_replace(*args):
        raise OSError("disk error")

    monkeypatch.setattr("voicepqr.storage.os.replace", fail_replace)
    with pytest.raises(OSError):
        atomic_json(path, {"complete": "new"})
    assert path.read_bytes() == before
    assert list(tmp_path.glob("*.tmp")) == []


def test_two_servers_cannot_share_the_same_store(tmp_path):
    first, second = FileStore(tmp_path), FileStore(tmp_path)
    first.acquire_process_lease()
    try:
        with pytest.raises(StorageError, match="另一个"):
            second.acquire_process_lease()
    finally:
        first.release_process_lease()
    second.acquire_process_lease()
    second.release_process_lease()


def test_restart_interrupts_only_incomplete_jobs_and_cleans_partial_audio(tmp_path):
    store = FileStore(tmp_path)
    ids = {}
    for status in ("queued", "running", "completed"):
        identifier = new_id()
        ids[status] = identifier
        store.create_job({"id": identifier, "created_at": "2026-01-01", "status": status})
        store.job_audio_path(identifier).write_bytes(b"partial or complete")
    store.mark_interrupted()
    for status in ("queued", "running"):
        assert store.get_job(ids[status])["status"] == "failed"
        assert not store.job_audio_path(ids[status]).exists()
    assert store.get_job(ids["completed"])["status"] == "completed"
    assert store.job_audio_path(ids["completed"]).exists()


def test_pruning_keeps_every_active_job(tmp_path):
    store = FileStore(tmp_path)
    active_id = new_id()
    store.create_job({"id": active_id, "created_at": "2020", "status": "running"})
    for i in range(4):
        store.create_job({"id": new_id(), "created_at": f"2026-{i}", "status": "completed"})
    store.prune_jobs(keep=2)
    records = store.list_jobs()
    assert len(records) == 3
    assert store.get_job(active_id)["status"] == "running"


def test_symlink_directory_is_not_followed(tmp_path):
    store = FileStore(tmp_path / "data")
    outside = tmp_path / "outside"
    outside.mkdir()
    identifier = new_id()
    try:
        (store.profiles_dir / identifier).symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Creating symlinks is unavailable on this platform")
    with pytest.raises(RecordNotFound):
        store.get_profile(identifier)
    assert store.list_profiles() == []

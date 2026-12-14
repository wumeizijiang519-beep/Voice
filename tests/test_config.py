import pytest

from voicepqr.config import Settings


def test_remote_binding_needs_long_token(tmp_path):
    for token in [None, "short"]:
        with pytest.raises(ValueError, match="24"):
            Settings(data_dir=tmp_path, host="0.0.0.0", api_token=token).validate_bind_security()
    Settings(data_dir=tmp_path, host="0.0.0.0", api_token="x" * 32).validate_bind_security()


def test_local_is_default(tmp_path, monkeypatch):
    for key in ("VOICEPQR_HOST", "VOICEPQR_BACKEND", "VOICEPQR_MODEL", "VOICEPQR_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(data_dir=tmp_path)
    assert settings.host == "127.0.0.1" and settings.backend == "qwen"
    assert settings.model_id.endswith("1.7B-Base")
    settings.validate_bind_security()

"""Use synthetic bytes in real temporary Git repositories, never user audio."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "scripts" / "check_private_files.py"


def git(repository: Path, *arguments: str):
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.fixture
def repository(tmp_path):
    destination = tmp_path / "仓库 with spaces"
    destination.mkdir()
    git(destination, "init", "-q")
    git(destination, "config", "user.name", "Privacy test")
    git(destination, "config", "user.email", "privacy-test@example.invalid")
    return destination


def stage(repository, path, content):
    destination = repository / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    git(repository, "add", "-f", "--", path)
    return destination


def run_check(repository, *arguments, python_io_encoding=None):
    environment = os.environ.copy()
    if python_io_encoding is not None:
        environment["PYTHONIOENCODING"] = python_io_encoding
    return subprocess.run(
        [sys.executable, str(CHECKER), *arguments],
        cwd=repository,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=environment,
    )


def reported_paths(stderr):
    """Recover JSON-quoted paths with either Unicode or safe ASCII escapes."""
    decoder = json.JSONDecoder()
    paths = []
    for line in stderr.splitlines():
        if not line.startswith('  "'):
            continue
        message = line.lstrip()
        path, end = decoder.raw_decode(message)
        assert isinstance(path, str)
        assert message[end:].startswith(": ")
        paths.append(path)
    return paths


def test_plain_source_and_documentation_pass_without_false_media_matches(repository):
    stage(repository, "src/codec.py", b'PREFIX = b"RIFF\\x00\\x00\\x00\\x00WAVE"\n')
    stage(
        repository,
        "docs/上游模型 说明.md",
        "使用 FLAC、OggS、MP3、WebM、MP4；不要上传音频。\n".encode(),
    )
    stage(
        repository,
        ".env.example",
        b"VOICEPQR_MODEL=Qwen/Qwen3-TTS-12Hz-1.7B-Base\nVOICEPQR_API_TOKEN=\n",
    )
    result = run_check(repository)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "no-private-data\n"
    assert result.stderr == ""


@pytest.mark.parametrize(
    "path",
    [
        "my voice.WAV",
        "checkpoint.safetensors",
        "speaker.embedding",
        "prompt.pkl",
        "data/profile.json",
        "outputs/transcript.json",
        "models/config.json",
        "recordings/note.txt",
        "nested/profiles/reference.json",
        ".env",
        ".env.local",
    ],
)
def test_private_paths_block_even_if_current_contents_look_like_text(repository, path):
    stage(repository, path, b"ordinary text for a synthetic test\n")
    result = run_check(repository, "--staged")
    assert result.returncode == 1
    assert "Commit blocked" in result.stderr
    assert reported_paths(result.stderr) == [path]
    assert "ordinary text for a synthetic test" not in result.stderr


@pytest.mark.parametrize(
    "header",
    [
        b"RIFF\x24\x00\x00\x00WAVEfmt ",
        b"fLaC",
        b"OggS",
        b"ID3\x04\x00\x00",
        b"\xff\xfb\x90\x64",
        b"\x1a\x45\xdf\xa3",
        b"\x00\x00\x00\x20ftypisom",
        b"\x93NUMPY\x01\x00",
        b"\x80\x04",
        b"PK\x03\x04",
    ],
)
def test_media_and_serialized_artifacts_cannot_hide_under_a_text_extension(repository, header):
    stage(repository, "重命名后的 文件.txt", header + b"synthetic payload" * 8)
    result = run_check(repository)
    assert result.returncode == 1
    assert reported_paths(result.stderr) == ["重命名后的 文件.txt"]


@pytest.mark.parametrize("python_io_encoding", ["ascii", "utf-8"])
def test_rejected_unicode_path_round_trips_in_ascii_and_utf8_output(repository, python_io_encoding):
    path = "工程录音 片段.txt"
    stage(repository, path, b"RIFF\x24\x00\x00\x00WAVEfmt synthetic")
    result = run_check(repository, python_io_encoding=python_io_encoding)
    assert result.returncode == 1
    assert "Commit blocked" in result.stderr
    assert "WAV/AVI" in result.stderr
    assert reported_paths(result.stderr) == [path]
    if python_io_encoding == "ascii":
        assert "\\u" in result.stderr
        result.stderr.encode("ascii")
    else:
        assert path in result.stderr


def test_scans_index_object_after_worktree_was_replaced_with_plain_text(repository):
    path = stage(repository, "looks harmless.txt", b"RIFF\x24\x00\x00\x00WAVEfmt synthetic")
    path.write_text("Only ordinary source text remains in the working tree.\n", encoding="utf-8")
    result = run_check(repository)
    assert result.returncode == 1
    assert "WAV/AVI" in result.stderr


def test_large_binary_rejected_but_large_utf8_document_allowed(repository):
    stage(repository, "docs/reference.md", ("这是公开的技术说明。\n" * 100000).encode())
    clean = run_check(repository)
    assert clean.returncode == 0, clean.stderr
    stage(repository, "opaque.asset", b"\x00\x01" * (1024 * 1024))
    blocked = run_check(repository)
    assert blocked.returncode == 1
    assert "exceeds 1 MiB" in blocked.stderr


def test_all_tracked_scans_existing_index_objects_not_just_changed_paths(repository):
    stage(repository, "existing.wav", b"synthetic test only")
    # This temporary repository intentionally has no hook, to model an old unsafe
    # commit. The all-tracked mode must reveal it even with no staged changes.
    git(repository, "commit", "-q", "-m", "synthetic baseline")
    assert run_check(repository, "--staged").returncode == 0
    assert run_check(repository, "--all-tracked").returncode == 1


def test_removing_a_private_file_from_the_index_is_permitted(repository):
    stage(repository, "old.wav", b"synthetic test only")
    git(repository, "commit", "-q", "-m", "synthetic baseline")
    git(repository, "rm", "--", "old.wav")
    assert run_check(repository).returncode == 0
    assert run_check(repository, "--all-tracked").returncode == 0


def test_renamed_media_is_checked_at_its_new_name(repository):
    stage(repository, "before.wav", b"RIFF\x24\x00\x00\x00WAVEfmt synthetic")
    git(repository, "commit", "-q", "-m", "synthetic baseline")
    git(repository, "mv", "--", "before.wav", "after.txt")
    result = run_check(repository)
    assert result.returncode == 1
    assert reported_paths(result.stderr) == ["after.txt"]


def test_outside_a_git_repository_fails_closed(tmp_path):
    result = run_check(tmp_path)
    assert result.returncode == 2
    assert "could not complete" in result.stderr


def test_hook_rejects_an_accidental_audio_commit(repository):
    hooks = repository / ".githooks"
    hooks.mkdir()
    source_hook = CHECKER.parents[1] / ".githooks" / "pre-commit"
    hook = hooks / "pre-commit"
    hook.write_bytes(source_hook.read_bytes())
    hook.chmod(0o755)
    scripts = repository / "scripts"
    scripts.mkdir()
    (scripts / CHECKER.name).write_bytes(CHECKER.read_bytes())
    git(repository, "config", "core.hooksPath", ".githooks")
    stage(repository, "mistake.mp3", b"synthetic test only")
    result = subprocess.run(
        ["git", "-C", str(repository), "commit", "-m", "must fail"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "Commit blocked" in result.stderr

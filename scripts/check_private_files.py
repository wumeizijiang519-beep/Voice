#!/usr/bin/env python3
"""Stop accidental commits of recordings, voice profiles and model artifacts.

This script uses only the Python standard library and reads Git *index objects*,
not working-tree contents. The default checks added/modified index entries;
--all-tracked checks every index entry (suitable for a final review or CI).

This is an accidental-upload guard, not a data-loss-prevention guarantee. It does
not scrub Git history or recognize every encoded/renamed private representation.
Someone with control of the repository can bypass a local Git hook.
"""

from __future__ import annotations

import argparse
import codecs
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Iterable

BINARY_LIMIT = 1024 * 1024
CHUNK_SIZE = 64 * 1024

PRIVATE_DIRECTORIES = frozenset(
    {
        "data",
        "models",
        "outputs",
        "recordings",
        "samples",
        "profiles",
        "embeddings",
        "voice_profiles",
        "voice-profiles",
        "voice_prompts",
        "voice-prompts",
        "prompt_cache",
        "prompt-cache",
    }
)
AUDIO_VIDEO_SUFFIXES = frozenset(
    {
        ".wav",
        ".wave",
        ".flac",
        ".mp3",
        ".mp2",
        ".m4a",
        ".m4b",
        ".aac",
        ".ogg",
        ".oga",
        ".opus",
        ".aif",
        ".aiff",
        ".aifc",
        ".alac",
        ".wma",
        ".amr",
        ".au",
        ".snd",
        ".caf",
        ".pcm",
        ".raw",
        ".mid",
        ".midi",
        ".webm",
        ".mp4",
        ".m4v",
        ".mkv",
        ".avi",
        ".mov",
        ".mpeg",
        ".mpg",
        ".wmv",
        ".3gp",
        ".3g2",
        ".m2ts",
        ".mts",
        ".flv",
        ".vob",
        ".ogv",
    }
)
MODEL_SUFFIXES = frozenset(
    {
        ".safetensors",
        ".pt",
        ".pth",
        ".ckpt",
        ".bin",
        ".onnx",
        ".h5",
        ".hdf5",
        ".tflite",
        ".pkl",
        ".pickle",
        ".joblib",
        ".npy",
        ".npz",
        ".msgpack",
        ".gguf",
        ".ggml",
        ".pb",
        ".model",
        ".weights",
        ".embedding",
        ".embeddings",
        ".embed",
        ".params",
    }
)
# An archive can hide recordings from an ordinary extension check. Source and
# dependency manifests belong in this repository; bundled dependencies do not.
ARCHIVE_SUFFIXES = frozenset(
    {
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".whl",
    }
)


class CheckError(RuntimeError):
    pass


@dataclass(frozen=True)
class IndexEntry:
    path: str
    object_id: str
    mode: str
    stage: int


def git(*arguments: str, stdin: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(
            ["git", *arguments],
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise CheckError("Git is unavailable; the privacy check did not run.") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise CheckError(detail[:500] or "A local Git inspection failed.")
    return result.stdout


def index_snapshot() -> tuple[bytes, list[IndexEntry]]:
    raw = git("ls-files", "--stage", "--full-name", "-z")
    entries: list[IndexEntry] = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            metadata, path = record.split(b"\t", 1)
            mode, object_id, stage = metadata.decode("ascii").split()
            entries.append(IndexEntry(os.fsdecode(path), object_id, mode, int(stage)))
        except (ValueError, UnicodeError) as exc:
            raise CheckError("Could not read the Git index safely.") from exc
    return raw, entries


def staged_paths() -> set[str]:
    # --no-renames treats a rename as deletion + addition, so the new name and
    # its actual indexed content are both reviewed. Deleted files need no scan.
    raw = git(
        "diff",
        "--cached",
        "--name-only",
        "--diff-filter=ACMRT",
        "--no-renames",
        "--no-relative",
        "-z",
    )
    return {os.fsdecode(path) for path in raw.split(b"\0") if path}


def path_reason(path: str) -> str | None:
    pure = PurePosixPath(path)
    parts = tuple(part.casefold() for part in pure.parts)
    if any(part in PRIVATE_DIRECTORIES for part in parts[:-1]):
        return "private runtime directory (recordings, profiles, outputs or models)"
    name = parts[-1] if parts else ""
    if name != ".env.example" and (
        name == ".env" or name.startswith(".env.") or name.endswith(".env")
    ):
        return "private environment configuration; only .env.example is allowed"
    suffix = pure.suffix.casefold()
    if suffix in AUDIO_VIDEO_SUFFIXES:
        return "audio/video file extension"
    if suffix in MODEL_SUFFIXES:
        return "model, embedding or serialized binary extension"
    if suffix in ARCHIVE_SUFFIXES:
        return "archive that may contain private recordings or model artifacts"
    return None


def magic_reason(prefix: bytes) -> str | None:
    if len(prefix) >= 12:
        if prefix[:4] in {b"RIFF", b"RF64", b"RIFX"} and prefix[8:12] in {b"WAVE", b"AVI "}:
            return "WAV/AVI media signature, regardless of the filename"
        if prefix[:4] == b"FORM" and prefix[8:12] in {b"AIFF", b"AIFC"}:
            return "AIFF audio signature"
    if prefix.startswith((b"fLaC", b"OggS", b"ID3", b".snd", b"#!AMR", b"MThd")):
        return "FLAC/Ogg/MP3/other audio signature"
    if prefix.startswith(b"\x1a\x45\xdf\xa3"):
        return "WebM/Matroska media signature"
    if len(prefix) >= 12 and prefix[4:8] in {b"ftyp", b"moov", b"mdat"}:
        # AVIF/HEIF still images also use ISO boxes. Do not label them as speech
        # or video; the large-binary rule continues to apply independently.
        image_brands = {
            b"avif",
            b"avis",
            b"heic",
            b"heix",
            b"hevc",
            b"hevx",
            b"mif1",
            b"msf1",
            b"jp2 ",
        }
        if prefix[4:8] != b"ftyp" or prefix[8:12] not in image_brands:
            return "MP4/QuickTime media signature"
    if len(prefix) >= 4 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0:
        version = (prefix[1] >> 3) & 0x03
        layer = (prefix[1] >> 1) & 0x03
        bitrate = prefix[2] >> 4
        sample_rate = (prefix[2] >> 2) & 0x03
        if version != 1 and layer != 0 and bitrate != 15 and sample_rate != 3:
            return "MPEG/MP3 audio frame signature"
        if prefix[1] & 0xF6 == 0xF0:
            return "AAC audio frame signature"
    if prefix.startswith((b"\x93NUMPY", b"GGUF", b"GGML")):
        return "NumPy/model binary signature"
    if len(prefix) >= 2 and prefix[0] == 0x80 and prefix[1] in {2, 3, 4, 5}:
        return "Python pickle/serialized model signature"
    if prefix.startswith(
        (
            b"PK\x03\x04",
            b"PK\x05\x06",
            b"PK\x07\x08",
            b"\x1f\x8b",
            b"BZh",
            b"\xfd7zXZ\x00",
            b"7z\xbc\xaf\x27\x1c",
            b"Rar!\x1a\x07",
        )
    ) or (len(prefix) > 262 and prefix[257:262] == b"ustar"):
        return "archive signature that could hide private audio or model artifacts"
    return None


def object_info(entries: Iterable[IndexEntry]) -> dict[str, tuple[str, int]]:
    object_ids = tuple(dict.fromkeys(entry.object_id for entry in entries))
    if not object_ids:
        return {}
    result = git(
        "cat-file",
        "--batch-check=%(objectname) %(objecttype) %(objectsize)",
        stdin=("\n".join(object_ids) + "\n").encode("ascii"),
    )
    information: dict[str, tuple[str, int]] = {}
    for line in result.decode("ascii").splitlines():
        try:
            object_id, object_type, size = line.split()
            information[object_id] = (object_type, int(size))
        except ValueError as exc:
            raise CheckError("An indexed Git object could not be inspected.") from exc
    if set(information) != set(object_ids):
        raise CheckError("The Git object inventory was incomplete.")
    return information


def inspect_blob(object_id: str, size: int) -> str | None:
    """Read an immutable indexed blob without retaining it in memory or on disk."""
    process = subprocess.Popen(
        ["git", "cat-file", "blob", object_id],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    stopped_early = False
    try:
        first = process.stdout.read(min(CHUNK_SIZE, size))
        reason = magic_reason(first)
        if reason:
            stopped_early = True
            return reason
        if size <= BINARY_LIMIT:
            # Only a prefix is needed for small files. Ordinary small binary
            # assets such as a favicon are allowed, absent a forbidden signature.
            stopped_early = len(first) < size
            return None
        decoder = codecs.getincrementaldecoder("utf-8")("strict")
        chunk = first
        while chunk:
            if b"\x00" in chunk:
                stopped_early = True
                return "binary file exceeds 1 MiB"
            controls = sum(byte < 32 and byte not in (9, 10, 12, 13) for byte in chunk)
            if controls > max(16, len(chunk) // 100):
                stopped_early = True
                return "binary file exceeds 1 MiB"
            try:
                decoder.decode(chunk, final=False)
            except UnicodeError:
                stopped_early = True
                return "binary file exceeds 1 MiB"
            chunk = process.stdout.read(CHUNK_SIZE)
        try:
            decoder.decode(b"", final=True)
        except UnicodeError:
            return "binary file exceeds 1 MiB"
        return None
    finally:
        process.stdout.close()
        if stopped_early and process.poll() is None:
            process.terminate()
        try:
            return_code = process.wait(timeout=10)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise CheckError("A Git object inspection timed out.") from exc
        error = process.stderr.read()
        process.stderr.close()
        if return_code and not stopped_early:
            raise CheckError(
                error.decode("utf-8", errors="replace")[:500]
                or "Failed to inspect an indexed blob."
            )


def check(all_tracked: bool = False) -> list[tuple[str, str]]:
    original, entries = index_snapshot()
    if any(entry.stage != 0 for entry in entries):
        raise CheckError("Resolve unmerged Git index entries before running the privacy check.")
    if not all_tracked:
        changed = staged_paths()
        if index_snapshot()[0] != original:
            raise CheckError("The Git index changed during inspection; run the check again.")
        entries = [entry for entry in entries if entry.path in changed]
    problems: list[tuple[str, str]] = []
    pending: list[IndexEntry] = []
    for entry in entries:
        reason = path_reason(entry.path)
        if reason:
            problems.append((entry.path, reason))
        elif entry.mode == "160000":
            problems.append(
                (entry.path, "submodule contents cannot be audited by this source-only check")
            )
        else:
            pending.append(entry)
    information = object_info(pending)
    checked: dict[str, str | None] = {}
    for entry in pending:
        object_type, size = information[entry.object_id]
        if object_type != "blob":
            problems.append((entry.path, "unexpected non-blob object in the Git index"))
            continue
        if entry.object_id not in checked:
            checked[entry.object_id] = inspect_blob(entry.object_id, size)
        reason = checked[entry.object_id]
        if reason:
            problems.append((entry.path, reason))
    if index_snapshot()[0] != original:
        raise CheckError("The Git index changed during inspection; run the check again.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--staged", action="store_true", help="check added/modified index objects (default)"
    )
    mode.add_argument(
        "--all-tracked", action="store_true", help="check every index object before publishing/CI"
    )
    arguments = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        problems = check(all_tracked=arguments.all_tracked)
    except (CheckError, OSError) as exc:
        print(f"Privacy check could not complete: {exc}", file=sys.stderr)
        return 2
    if problems:
        print(
            "Commit blocked: keep voice data and model artifacts on this computer.", file=sys.stderr
        )
        for path, reason in problems:
            print(f"  {json.dumps(path, ensure_ascii=False)}: {reason}", file=sys.stderr)
        print(
            "Remove these paths from the Git index, then run the check again. File contents were not printed.",
            file=sys.stderr,
        )
        return 1
    print("no-private-data")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

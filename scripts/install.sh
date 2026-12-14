#!/usr/bin/env bash
# Install into this project's .venv only. Never run sudo or overwrite .env.
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
torch_flavor="cu128"
python_command=""

usage() {
  cat <<'USAGE'
Usage: bash scripts/install.sh [--torch cu128|cu126|cpu] [--python python3.12]

Creates/reuses the repository's Python 3.12 .venv.
cu128: NVIDIA CUDA 12.8 wheels (default)
cu126: NVIDIA CUDA 12.6 wheels
cpu:   CPU-only wheels; inference can be slow

Install ffmpeg, sox and libsndfile with your OS package manager first.
This script never changes system packages, GPU drivers or an existing .env.
USAGE
}

while (($#)); do
  case "$1" in
    --torch)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      torch_flavor="$2"; shift 2 ;;
    --python)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      python_command="$2"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2; exit 2 ;;
  esac
done

case "$torch_flavor" in
  cu128|cu126|cpu) ;;
  *) printf 'Choose --torch cu128, cu126, or cpu.\n' >&2; exit 2 ;;
esac

if [[ -z "$python_command" ]]; then
  if command -v python3.12 >/dev/null 2>&1; then
    python_command="python3.12"
  elif command -v python3 >/dev/null 2>&1; then
    python_command="python3"
  else
    printf 'Python 3.12 is required. Install it first, then rerun.\n' >&2
    exit 1
  fi
fi

"$python_command" -c 'import sys; assert sys.version_info[:2] == (3, 12), "VoicePQR requires Python 3.12. Use --python /path/to/python3.12."'
cd -- "$project_dir"
venv_dir="$project_dir/.venv"
if [[ -e "$venv_dir" ]]; then
  if [[ ! -f "$venv_dir/pyvenv.cfg" || ! -x "$venv_dir/bin/python" ]]; then
    printf '.venv exists but is not a usable Unix virtual environment. It was left unchanged.\n' >&2
    exit 1
  fi
else
  "$python_command" -m venv "$venv_dir"
fi
venv_python="$venv_dir/bin/python"
"$venv_python" -c 'import sys; assert sys.version_info[:2] == (3, 12), "Existing .venv is not Python 3.12; move it aside before installing."'

export PYTHONUTF8=1
export HF_HUB_DISABLE_TELEMETRY=1
export DO_NOT_TRACK=1
export GRADIO_ANALYTICS_ENABLED=False
"$venv_python" -m pip install --upgrade pip
# The local version suffix ensures an explicitly selected CPU/CUDA build is used
# even when the virtual environment already contains another 2.9.1 build.
"$venv_python" -m pip install \
  "torch==2.9.1+$torch_flavor" "torchaudio==2.9.1+$torch_flavor" \
  --index-url "https://download.pytorch.org/whl/$torch_flavor"
"$venv_python" -m pip install -e '.[tts]'
"$venv_python" -m pip check

if [[ ! -e .env && -f .env.example ]]; then
  cp -- .env.example .env
  printf 'Created .env from .env.example.\n'
elif [[ -e .env ]]; then
  printf 'Kept your existing .env unchanged.\n'
fi

if [[ -e .git && -f .githooks/pre-commit ]] && command -v git >/dev/null 2>&1; then
  git config --local core.hooksPath .githooks
  chmod +x .githooks/pre-commit
  printf 'Enabled the repository privacy pre-commit hook.\n'
fi

for audio_tool in ffmpeg sox; do
  if ! command -v "$audio_tool" >/dev/null 2>&1; then
    printf 'Missing optional system command: %s. See docs/DEPLOYMENT.md.\n' "$audio_tool"
  fi
done

"$venv_dir/bin/voicepqr" doctor
printf '\nInstallation complete. Download public model files and activate offline use:\n'
if [[ "$torch_flavor" == "cpu" ]]; then
  printf '.venv/bin/voicepqr download --size 0.6B --source huggingface --output models/qwen3-tts-0.6b --activate\n'
else
  printf '.venv/bin/voicepqr download --size 1.7B --source huggingface --output models/qwen3-tts-1.7b --activate\n'
fi
printf 'Then start locally: bash scripts/start.sh\n'

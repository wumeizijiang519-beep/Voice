#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
bind_host="127.0.0.1"
bind_port="7860"

while (($#)); do
  case "$1" in
    --host)
      [[ $# -ge 2 ]] || { printf '%s\n' '--host requires an address.' >&2; exit 2; }
      bind_host="$2"; shift 2 ;;
    --port)
      [[ $# -ge 2 ]] || { printf '%s\n' '--port requires a number.' >&2; exit 2; }
      bind_port="$2"; shift 2 ;;
    -h|--help)
      printf 'Usage: bash scripts/start.sh [--host 127.0.0.1] [--port 7860]\n'
      exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
  esac
done

voicepqr_command="$project_dir/.venv/bin/voicepqr"
if [[ ! -x "$voicepqr_command" ]]; then
  printf 'Install first: bash scripts/install.sh --torch cu128 (or cpu)\n' >&2
  exit 1
fi
cd -- "$project_dir"
export PYTHONUTF8=1
export HF_HUB_DISABLE_TELEMETRY=1
export DO_NOT_TRACK=1
export GRADIO_ANALYTICS_ENABLED=False
exec "$voicepqr_command" serve --host "$bind_host" --port "$bind_port"

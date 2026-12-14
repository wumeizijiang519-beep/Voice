# Deployment example. GPU execution must be validated on your own NVIDIA host.
FROM python:3.12-slim-bookworm

ARG TORCH_FLAVOR=cu128
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1 \
    GRADIO_ANALYTICS_ENABLED=False \
    PIP_NO_CACHE_DIR=1 \
    PATH="/opt/venv/bin:$PATH" \
    VOICEPQR_DATA_DIR=/app/data \
    HF_HOME=/app/cache/huggingface \
    VOICEPQR_ATTENTION=sdpa

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg sox libsndfile1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python -m venv /opt/venv

WORKDIR /app
# Copy only application sources, never arbitrary files from the working tree.
COPY pyproject.toml README.md LICENSE /app/
COPY src /app/src

RUN case "$TORCH_FLAVOR" in cu128|cu126|cpu) ;; *) exit 2 ;; esac \
    && python -m pip install --upgrade pip \
    && python -m pip install "torch==2.9.1+$TORCH_FLAVOR" "torchaudio==2.9.1+$TORCH_FLAVOR" \
       --index-url "https://download.pytorch.org/whl/$TORCH_FLAVOR" \
    && python -m pip install '.[tts]' \
    && python -m pip check \
    && useradd --create-home --uid 10001 voicepqr \
    && mkdir -p /app/data /app/cache /app/models \
    && chown -R voicepqr:voicepqr /app/data /app/cache /app/models

USER voicepqr
EXPOSE 7860
# Set VOICEPQR_API_TOKEN (at least 24 characters) before starting this container.
CMD ["voicepqr", "serve", "--host", "0.0.0.0", "--port", "7860"]

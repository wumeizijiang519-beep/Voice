"""VoicePQR: a local personal-voice synthesis studio."""

import os

# Set these before importing any model libraries. The application has no remote
# synthesis API, analytics endpoint or external assets.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

__version__ = "0.1.0"

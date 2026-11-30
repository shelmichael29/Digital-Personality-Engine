"""Enforce offline operation during model loading and transcription."""

import os
import socket
from contextlib import contextmanager
from threading import RLock
from unittest.mock import patch

from dpe.errors import DPEError

_LOCK = RLock()


def denied(host):
    raise DPEError(f"network access attempted during offline transcription: {host}")


@contextmanager
def offline():
    # Socket and environment changes are process-wide, so serialize ASR invocations.
    with _LOCK:
        env = {key: "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE",
                                   "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK")}
        env.update(PYANNOTE_METRICS_ENABLED="false", OTEL_SDK_DISABLED="true")
        with patch.dict(os.environ, env), \
                patch.object(socket.socket, "connect", lambda self, address: denied(address[0])), \
                patch.object(socket, "create_connection", lambda address, *a, **kw: denied(address[0])), \
                patch.object(socket, "getaddrinfo", lambda host, *a, **kw: denied(host)):
            yield

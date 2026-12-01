"""Enforce offline operation during model loading and transcription."""

import os
import socket
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock
from unittest.mock import patch

from dpe.errors import DPEError

_LOCK = RLock()
_ATTEMPTS = ContextVar("dpe_asr_network_attempts", default=None)


@contextmanager
def offline():
    # Nested guards share attempts so an outer caller cannot swallow a violation.
    with _LOCK:
        attempts = _ATTEMPTS.get()
        if attempts is None:
            attempts = []
        token = _ATTEMPTS.set(attempts)

        def denied(address):
            host = address[0] if isinstance(address, tuple) else address
            attempts.append(str(host))
            raise DPEError(f"network access attempted during offline transcription: {host}")

        env = {key: "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE",
                                   "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK")}
        env.update(PYANNOTE_METRICS_ENABLED="false", OTEL_SDK_DISABLED="true")
        try:
            with patch.dict(os.environ, env), \
                    patch.object(socket.socket, "connect", lambda self, address: denied(address)), \
                    patch.object(socket, "create_connection", lambda address, *a, **kw: denied(address)), \
                    patch.object(socket, "getaddrinfo", lambda host, *a, **kw: denied(host)):
                yield
        finally:
            _ATTEMPTS.reset(token)
            if attempts:
                raise DPEError("network access attempted during offline transcription: " + ", ".join(attempts)) from None

"""Shared curl transport for public dashboard JSON sources."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


class SyncError(RuntimeError):
    """A safe category that may be shown in local worker output."""

    def __init__(self, category: str):
        super().__init__(category)
        self.category = category


def safe_curl_json(url: str) -> dict[str, Any]:
    """Use macOS/system curl with verified TLS; do not weaken certificate checks."""
    temporary = tempfile.NamedTemporaryFile(prefix="part4-official-notice-", suffix=".json", delete=False)
    temporary.close()
    target = Path(temporary.name)
    try:
        last_error: str | None = None
        malformed_response = False
        for attempt in range(1, 4):
            if attempt > 1:
                time.sleep(2)
            from dashboard_diagnostics import emit
            from urllib.parse import urlsplit
            import uuid
            diagnostic = {'host': urlsplit(url).hostname, 'attempt': attempt, 'request_id': uuid.uuid4().hex}
            started = time.monotonic()
            emit('http_start', **diagnostic)
            try:
                completed = subprocess.run(
                    [
                        "/usr/bin/curl",
                        "--fail",
                        "--silent",
                        "--show-error",
                        "--location",
                        "--http1.1",
                        "--connect-timeout",
                        "15",
                        "--max-time",
                        "20",
                        "-A",
                        "Mozilla/5.0",
                        "-e",
                        "https://data.eastmoney.com/",
                        url,
                        "-o",
                        str(target),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=25,
                    check=False,
                )
                emit('http_end', **diagnostic, elapsed_ms=int((time.monotonic()-started)*1000), returncode=completed.returncode if completed.returncode >= 0 else None)
                if completed.returncode == 0:
                    payload = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(payload, dict):
                        return payload
                    malformed_response = True
                elif completed.returncode in (23, 26, 77):
                    # Local input/output or CA-file reads are not provider outages.
                    raise SyncError("official_notice_local_io_failed")
                else:
                    last_error = f"curl_{completed.returncode}"
            # Local launch/read/cleanup OSError must propagate without retry or
            # retention. Invalid response bodies are not transport failures.
            except json.JSONDecodeError:
                emit('http_error', **diagnostic, elapsed_ms=int((time.monotonic()-started)*1000))
                malformed_response = True
            except subprocess.TimeoutExpired:
                emit('http_error', **diagnostic, elapsed_ms=int((time.monotonic()-started)*1000))
                last_error = "timeout"

        if malformed_response:
            raise SyncError("official_notice_response_shape_invalid")
        raise SyncError("official_notice_transport_failed") from RuntimeError(last_error or "unknown")
    finally:
        target.unlink(missing_ok=True)

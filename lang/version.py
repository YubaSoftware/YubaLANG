"""YubaLANG release and runtime version information."""

from __future__ import annotations

import json
import platform
import sys

from .packages import SUPPORTED_YUBALANG


VERSION = "1.4.0"
LANGUAGE_VERSION = SUPPORTED_YUBALANG


def version_info() -> dict[str, object]:
    """Return machine-readable version and runtime details."""
    return {
        "name": "YubaLANG",
        "version": VERSION,
        "languageVersion": LANGUAGE_VERSION,
        "python": platform.python_version(),
        "platform": sys.platform,
        "executable": sys.executable,
    }


def format_json() -> str:
    return json.dumps(version_info(), indent=2, ensure_ascii=False)

"""The Living Evidence logo files that ship with the package.

Exact copies of the files in assets/logo/ (a test compares them), so an installed
copy has them too. To change the logo, replace the files there and copy them here.
"""
from __future__ import annotations

import base64
from pathlib import Path

LOGO_DIR = Path(__file__).parent / "logo_files"


def svg_data_uri(name: str) -> str:
    """An SVG as a data: address, for a page that must work as a single file."""
    data = base64.b64encode((LOGO_DIR / name).read_bytes()).decode("ascii")
    return f"data:image/svg+xml;base64,{data}"

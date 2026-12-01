from __future__ import annotations

from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"


@pytest.mark.skipif(not SCRIPTS_DIR.is_dir(), reason="scripts/ no está disponible")
def test_powershell_scripts_with_accents_have_utf8_bom() -> None:
    # The server tasks run on Windows PowerShell 5.1, which reads BOM-less scripts in the
    # ANSI code page: «sincronización» reached the application as «sincronizaciÃ³n».
    missing = [
        path.name
        for path in sorted(SCRIPTS_DIR.glob("*.ps1"))
        if not path.read_bytes().startswith(b"\xef\xbb\xbf")
        and not path.read_bytes().isascii()
    ]
    assert missing == []

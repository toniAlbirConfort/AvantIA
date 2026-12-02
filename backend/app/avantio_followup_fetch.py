"""Read the "Estado seguimiento" of Avantio requests from their detail pages (read only).

Runs on the server with the host runner, next to app.avantio_chrome_export, and reuses the
session of the dedicated Chrome. It only sends GET requests for request detail pages built
from a numeric record id: no navigation, clicks or forms, so nothing changes in Avantio.
The worker builds the queue and stores the results (app.followups); this module needs
only the standard library and Playwright, which is all the host runner has.

Exit codes: 0 finished, 2 stopped early (session lost, blocked, page changed or time
limit; the results read until then are still written), 3 bad input.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import random
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

CDP_ENDPOINT = "http://127.0.0.1:9222"
HOST = "app.avantio.pro"
DETAIL_URL = "https://" + HOST + "/index.php?module=Compromisos&action=DetailView&record={record}"
RECORD = re.compile(r"\d{4,12}")
STATUS_BLOCK = re.compile(
    r'id="bloqueEstadoSeg".*?class="dataInputResponsive"[^>]*>(.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)
DETAIL_MARKER = 'id="bloqueEntrada"'
LOGIN_FORM = re.compile(r'<input[^>]+type="password"', re.IGNORECASE)
MAX_PAGE_BYTES = 3_000_000
MAX_ITEMS = 1000
# Consecutive pages without the status block mean Avantio changed the page: stop.
MAX_CONSECUTIVE_FAILURES = 3


class StopReading(Exception):
    pass


def parse_followup(page: str) -> str | None:
    """The status text of a detail page; "" when Avantio shows none, None when absent."""
    match = STATUS_BLOCK.search(page)
    if match is None:
        return None
    text = re.sub(r"<[^>]+>", " ", match.group(1))
    return " ".join(html.unescape(text).split())[:120]


def decode_page(body: bytes, content_type: str) -> str:
    """Avantio may serve the page in Latin-1: honour the charset, else try UTF-8 first."""
    match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
    if match:
        try:
            return body.decode(match.group(1), errors="replace")
        except LookupError:
            pass
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("cp1252", errors="replace")


def _checked_path(value: Path, *, must_exist: bool) -> Path:
    root_value = os.environ.get("AVANTIO_IMPORT_DIR", "").strip()
    if not root_value:
        raise ValueError("AVANTIO_IMPORT_DIR no está configurada en la tarea del servidor.")
    root = Path(root_value).resolve()
    path = value.resolve()
    if (
        path.parent != root
        or not path.name.startswith("avantio-followup-")
        or path.suffix.lower() != ".json"
        or (must_exist and not path.is_file())
    ):
        raise ValueError("La ruta del archivo de seguimiento está fuera de la carpeta autorizada.")
    return path


def _queue(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError("La cola de seguimiento no es válida.")
    queue = []
    for item in items:
        locator = str(item.get("locator") or "") if isinstance(item, dict) else ""
        record = str(item.get("record") or "") if isinstance(item, dict) else ""
        if not RECORD.fullmatch(record) or not locator.startswith(record + "-"):
            raise ValueError("La cola de seguimiento contiene una ficha no válida.")
        queue.append({"locator": locator, "record": record})
    return queue


async def read_followups(
    queue: list[dict], *, delay: float, max_seconds: float, results: list[dict]
) -> None:
    started = time.monotonic()
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.connect_over_cdp(CDP_ENDPOINT, timeout=10_000)
        except PlaywrightError as exc:
            raise StopReading("Chrome dedicado de Avantio no está disponible.") from exc
        if not browser.contexts:
            raise StopReading("Chrome dedicado de Avantio no tiene la sesión abierta.")
        request = browser.contexts[0].request
        consecutive_failures = 0
        for index, item in enumerate(queue):
            if time.monotonic() - started > max_seconds:
                raise StopReading("Se alcanzó el tiempo máximo de lectura.")
            if index:
                await asyncio.sleep(delay * random.uniform(0.7, 1.3))
            try:
                # Without Avantio's per-link "avs" token the page answers 302 to Home but
                # still sends the whole detail page in the body: read it, never follow.
                response = await request.get(
                    DETAIL_URL.format(record=item["record"]), timeout=30_000, max_redirects=0
                )
                body = await response.body()
            except PlaywrightError as exc:
                results.append({"locator": item["locator"], "error": "Sin respuesta de Avantio"})
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    raise StopReading("Avantio no responde a las fichas de peticiones.") from exc
                continue
            if urlsplit(response.url).hostname != HOST:
                raise StopReading("Avantio redirigió fuera de su dominio.")
            if response.status in (401, 403, 429):
                raise StopReading(f"Avantio bloqueó la lectura (HTTP {response.status}).")
            page = decode_page(body[:MAX_PAGE_BYTES], response.headers.get("content-type", ""))
            readable = response.status < 400
            if DETAIL_MARKER not in page and (
                LOGIN_FORM.search(page) or "login" in response.headers.get("location", "").lower()
            ):
                raise StopReading("La sesión de Avantio no está iniciada.")
            status = parse_followup(page) if readable else None
            if status is None:
                error = (
                    f"HTTP {response.status}" if not readable
                    else "La ficha no muestra el estado de seguimiento"
                )
                results.append({"locator": item["locator"], "error": error})
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    raise StopReading(
                        "Las fichas de Avantio ya no muestran el estado de seguimiento."
                    )
                continue
            consecutive_failures = 0
            results.append({"locator": item["locator"], "status": status})


def main() -> int:
    parser = argparse.ArgumentParser(description="Lee el estado de seguimiento de peticiones")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--delay", type=float, default=4.5)
    parser.add_argument("--max-seconds", type=float, default=2400)
    args = parser.parse_args()
    try:
        source = _checked_path(args.input, must_exist=True)
        output = _checked_path(args.output, must_exist=False)
        queue = _queue(source)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else "No se pudo leer la cola.")
        return 3

    results: list[dict] = []
    code, message = 0, f"Seguimiento leído en {len(queue)} peticiones."
    try:
        asyncio.run(read_followups(
            queue, delay=max(args.delay, 1.0), max_seconds=args.max_seconds, results=results
        ))
    except StopReading as exc:
        code, message = 2, str(exc)
    except Exception as exc:
        code, message = 2, f"Error inesperado del lector ({type(exc).__name__})."
    output.write_text(json.dumps({"results": results}, ensure_ascii=False), encoding="utf-8")
    # Always stdout: Windows PowerShell 5.1 with ErrorActionPreference Stop turns stderr of
    # a redirected native command into an exception, and the partial results would be lost.
    print(message)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

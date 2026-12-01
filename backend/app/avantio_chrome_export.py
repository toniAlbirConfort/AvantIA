from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

CDP_ENDPOINT = "http://127.0.0.1:9222"
HOME_URL = "https://app.avantio.pro/"
MAX_DOWNLOAD_BYTES = 10_000_000


class ExportError(Exception):
    pass


def _resolve_output(output: Path) -> Path:
    import_root_value = os.environ.get("AVANTIO_IMPORT_DIR", "").strip()
    if not import_root_value:
        raise ExportError("AVANTIO_IMPORT_DIR no está configurada en la tarea del servidor.")
    import_root = Path(import_root_value).resolve()
    resolved = output.resolve()
    if (
        resolved.parent != import_root
        or not resolved.name.startswith("avantio-")
        or resolved.suffix.lower() != ".csv"
    ):
        raise ExportError("La ruta temporal del CSV está fuera de la carpeta autorizada.")
    return resolved


# True when a click at the element's centre would land on it. Avantio keeps folded submenus
# in the DOM with zero height and overflow hidden: Playwright reports their entries as visible,
# but the entries below cover them and a click times out. A closed side drawer keeps its
# entries to the left of the viewport, where no scrolling reaches them. The menu lives in a
# shadow root, so the hit test runs against the element's own root. Elements above or below
# the viewport are left to Playwright, which scrolls them into view before clicking.
RECEIVES_CLICKS_JS = """
element => {
    const box = element.getBoundingClientRect();
    if (!box.width || !box.height) return false;
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    if (x < 0 || x >= window.innerWidth) return false;
    if (y < 0 || y >= window.innerHeight) return true;
    const root = element.getRootNode();
    const hit = (root.elementFromPoint ? root : document).elementFromPoint(x, y);
    return hit !== null && (hit === element || element.contains(hit));
}
"""


async def _receives_clicks(candidate) -> bool:
    try:
        return bool(await candidate.evaluate(RECEIVES_CLICKS_JS))
    except PlaywrightError:
        # Without a hit test, keep the previous behaviour rather than hide the control.
        return True


async def _clickable(candidate) -> bool:
    return await candidate.is_visible() and await _receives_clicks(candidate)


# Labels that render after the page itself. The click waits until one of them can take it:
# right after loading, the bookings list is still covered by a translucent loading layer.
LATE_LABELS = frozenset({"Más acciones", "Listado de reservas", "Descargar CSV"})
# Every row of the bookings list has an icon-only ⋮ button whose aria-label is also
# «Más acciones». Only the toolbar button shows the text, so it is matched by text alone;
# a role match could re-resolve to a row menu while the list re-renders.
TEXT_ONLY_LABELS = frozenset({"Más acciones"})


async def _click_visible_label(page, label: str, roles: tuple[str, ...]) -> None:
    if label in TEXT_ONLY_LABELS:
        roles = ()
    if label in LATE_LABELS:
        locator = page.get_by_text(label, exact=True)
        for _ in range(MENU_WAIT_STEPS):
            if await _any_clickable(locator):
                break
            await page.wait_for_timeout(MENU_WAIT_MS)

    for role in roles:
        locator = page.get_by_role(role, name=label, exact=True)
        visible = []
        for index in range(await locator.count()):
            candidate = locator.nth(index)
            if await _clickable(candidate):
                visible.append(candidate)
        if visible:
            if label in ("Reservas", "Más acciones") and len(visible) > 1:
                # The navigation item and toolbar action are above duplicate dashboard/row labels.
                candidates = []
                for candidate in visible:
                    bounds = await candidate.bounding_box()
                    if bounds is not None:
                        candidates.append((bounds["y"], candidate))
                if candidates:
                    visible = [min(candidates, key=lambda item: item[0])[1]]
            await visible[0].click()
            return

    locator = page.get_by_text(label, exact=True)
    visible = []
    for index in range(await locator.count()):
        candidate = locator.nth(index)
        if await _clickable(candidate):
            visible.append(candidate)
    if label in ("Reservas", "Más acciones") and len(visible) > 1:
        # These text-only controls can be duplicated by dashboard and row content.
        candidates = []
        for candidate in visible:
            bounds = await candidate.bounding_box()
            if bounds is not None:
                candidates.append((bounds["y"], candidate))
        if candidates:
            visible = [min(candidates, key=lambda item: item[0])[1]]
    if len(visible) == 1:
        await visible[0].click()
        return
    raise ExportError(f"No se encontró el control «{label}» en Avantio.")


MENU_TOGGLE_SELECTORS = (
    'button[aria-label*="menu" i]',
    'button[aria-label*="menú" i]',
    'button[aria-label*="navigation" i]',
    'button[aria-label*="navegación" i]',
    'button[title*="menu" i]',
    'button[title*="menú" i]',
    'button.navbar-toggler',
    'button.sidebar-toggle',
    'button:has(.fa-bars)',
    '[role="button"]:has(.fa-bars)',
    'div.tabBarraSuperior.flexBarraSuperior',
    '.fa-bars',
)
MENU_WAIT_STEPS = 40
MENU_WAIT_MS = 250


async def _any_visible(locator) -> bool:
    for index in range(await locator.count()):
        if await locator.nth(index).is_visible():
            return True
    return False


async def _navigation_visible(page) -> bool:
    for role in ("menuitem", "link", "button"):
        if await _any_visible(page.get_by_role(role, name="Reservas", exact=True)):
            return True
    return await _any_visible(page.get_by_text("Reservas", exact=True))


async def _open_menu(page) -> None:
    """Make the «Reservas» entry reachable in either Avantio layout.

    Narrow windows hide the navigation behind a ☰ button; wide windows show the side menu
    permanently and have no such button. The page is a SPA, so wait for either to render.
    """
    for _ in range(MENU_WAIT_STEPS):
        for selector in MENU_TOGGLE_SELECTORS:
            locator = page.locator(selector)
            for index in range(await locator.count()):
                candidate = locator.nth(index)
                if await candidate.is_visible():
                    await candidate.click()
                    return
        if await _navigation_visible(page):
            return
        await page.wait_for_timeout(MENU_WAIT_MS)
    raise ExportError("No se encontró el menú de navegación de Avantio.")


async def _any_clickable(locator) -> bool:
    for index in range(await locator.count()):
        if await _clickable(locator.nth(index)):
            return True
    return False


async def _reveal_menu_entry(page, label: str) -> None:
    """Reopen the side menu when ``label`` is rendered but out of reach.

    «Reservas» now opens the bookings list itself, and that page keeps the side menu as a
    closed drawer: «Listado de reservas» sits to the left of the viewport until ☰ opens it.
    The toggle is only clicked when the entry is unreachable, because it also closes the menu.
    """
    locator = page.get_by_text(label, exact=True)
    for _ in range(MENU_WAIT_STEPS):
        if await _any_visible(locator):
            break
        await page.wait_for_timeout(MENU_WAIT_MS)
    if await _any_clickable(locator):
        return
    await _open_menu(page)
    for _ in range(MENU_WAIT_STEPS):
        if await _any_clickable(locator):
            return
        await page.wait_for_timeout(MENU_WAIT_MS)


async def _login_form_visible(page) -> bool:
    passwords = page.locator('input[type="password"]')
    for index in range(await passwords.count()):
        if await passwords.nth(index).is_visible():
            return True
    return False


# Generic credential in the Windows Credential Manager of the account that runs the task,
# saved by scripts/set-avantio-credential.ps1. It never goes through .env, Git or Docker.
CREDENTIAL_TARGET = "AvantIA/Avantio"
USERNAME_SELECTORS = (
    "#user_name",
    'input[name="user_name"]',
    'input[autocomplete="username"]',
    'input[type="email"]',
)
LOGIN_BUTTON_SELECTORS = ("#login_button", 'input[type="submit"]', 'button[type="submit"]')
# Avantio ships an access-verification module that stays hidden (show="false") on a known
# device. If it shows up, a person has to type the code: the export never tries to get it.
OTP_PRESENT_SELECTORS = ('avantio-request-access-extension:not([show="false"])',)
OTP_VISIBLE_SELECTORS = (
    'input[autocomplete="one-time-code"]',
    'input[name*="otp" i]',
    'input[id*="otp" i]',
)
LOGIN_WAIT_STEPS = 120
EXPIRED = "La sesión de Avantio ha caducado"
SIGN_IN_YOURSELF = "Inicia sesión en el Chrome dedicado."


def read_windows_credential(target: str = CREDENTIAL_TARGET) -> tuple[str, str] | None:
    """User and password of a generic Windows credential, or None if there is none."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(CREDENTIALW)),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    pointer = ctypes.POINTER(CREDENTIALW)()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(pointer)):  # CRED_TYPE_GENERIC
        return None
    try:
        credential = pointer.contents
        blob = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
        username = credential.UserName or ""
        password = blob.decode("utf-16-le")
    finally:
        advapi32.CredFree(pointer)
    if not username or not password:
        return None
    return username, password


class AutoLogin:
    """Sign in again when Avantio shows its login form, at most once per expiry.

    Before submitting, a marker file records the attempt. It is removed when the form goes
    away and after every successful export. If the attempt is rejected or Avantio asks for a
    verification code, the marker stays and later runs do not try again until a person signs
    in and an export succeeds: a wrong password is never retried every 15 minutes.
    """

    def __init__(self, state_path: Path | None, read_credential=read_windows_credential):
        self.state_path = state_path
        self.read_credential = read_credential
        self.renewed = False

    @classmethod
    def from_environment(cls) -> AutoLogin:
        value = os.environ.get("AVANTIO_AUTOLOGIN_STATE", "").strip()
        return cls(Path(value) if value else None)

    def _paused_reason(self) -> str | None:
        if self.state_path is None or not self.state_path.is_file():
            return None
        try:
            reason = self.state_path.read_text(encoding="utf-8").strip()
        except OSError:
            reason = ""
        return reason or "intento anterior sin terminar"

    def _pause(self, reason: str) -> None:
        assert self.state_path is not None
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(reason, encoding="utf-8")

    def clear(self) -> None:
        if self.state_path is not None:
            self.state_path.unlink(missing_ok=True)

    async def sign_in(self, page) -> None:
        if self.state_path is None:
            raise ExportError(f"{EXPIRED}. {SIGN_IN_YOURSELF}")
        paused = self._paused_reason()
        if paused:
            raise ExportError(
                f"{EXPIRED} y el inicio automático está en pausa ({paused}). {SIGN_IN_YOURSELF}"
            )
        credential = self.read_credential()
        if credential is None:
            raise ExportError(
                f"{EXPIRED} y no hay credencial guardada para el inicio automático. "
                f"{SIGN_IN_YOURSELF}"
            )
        username_field = await _first_visible(page, USERNAME_SELECTORS)
        password_field = await _first_visible(page, ('input[type="password"]',))
        if username_field is None or password_field is None:
            raise ExportError(
                f"{EXPIRED} y no se reconoce el formulario de acceso. {SIGN_IN_YOURSELF}"
            )

        self._pause("intento anterior sin terminar")
        username, password = credential
        await username_field.fill(username)
        await password_field.fill(password)
        button = await _first_visible(page, LOGIN_BUTTON_SELECTORS)
        if button is not None:
            await button.click()
        else:
            await password_field.press("Enter")

        for _ in range(LOGIN_WAIT_STEPS):
            await page.wait_for_timeout(MENU_WAIT_MS)
            try:
                verification = await _verification_requested(page)
                form_visible = await _login_form_visible(page)
            except PlaywrightError:
                # The submit navigates: the old document can vanish between two checks.
                continue
            if verification:
                self._pause("Avantio pide un código de verificación")
                raise ExportError(
                    f"{EXPIRED} y Avantio pide un código de verificación. {SIGN_IN_YOURSELF}"
                )
            if not form_visible:
                # The marker stays until confirm(): the form can vanish while the page reloads.
                return
        self.reject()

    def confirm(self) -> None:
        self.clear()
        self.renewed = True

    def reject(self) -> None:
        self._pause("Avantio no aceptó el usuario o la contraseña guardados")
        raise ExportError(
            f"{EXPIRED} y Avantio no aceptó el usuario o la contraseña guardados. "
            f"{SIGN_IN_YOURSELF}"
        )


async def _sign_in_again(page, auto_login: AutoLogin, url: str, blocked: str) -> None:
    """Sign in, reopen ``url`` and confirm the login form is gone for good."""
    await auto_login.sign_in(page)
    response = await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    if response is not None and response.status == 403:
        raise ExportError(blocked)
    if await _login_form_visible(page):
        auto_login.reject()
    auto_login.confirm()


async def _first_visible(page, selectors: tuple[str, ...]):
    for selector in selectors:
        locator = page.locator(selector)
        for index in range(await locator.count()):
            candidate = locator.nth(index)
            if await candidate.is_visible():
                return candidate
    return None


async def _verification_requested(page) -> bool:
    for selector in OTP_PRESENT_SELECTORS:
        if await page.locator(selector).count():
            return True
    return await _first_visible(page, OTP_VISIBLE_SELECTORS) is not None


async def _download(page, browser, destination: Path) -> None:
    import_root = destination.parent.resolve()
    download_dir: Path | None = None
    cdp = None
    completed_files: list[str] = []

    def track_progress(event: dict) -> None:
        if event.get("state") == "completed" and event.get("filePath"):
            completed_files.append(str(event["filePath"]))

    try:
        cdp = await browser.new_browser_cdp_session()
        download_dir = Path(tempfile.mkdtemp(prefix="avantio-download-", dir=destination.parent))
        cdp.on("Browser.downloadProgress", track_progress)
        await cdp.send(
            "Browser.setDownloadBehavior",
            {
                "behavior": "allow",
                "downloadPath": str(download_dir),
                "eventsEnabled": True,
            },
        )
        async with page.expect_download(timeout=60_000) as download_info:
            await _click_visible_label(page, "Descargar CSV", ("menuitem", "button", "link"))
        download = await download_info.value
        if await download.failure():
            raise ExportError("Avantio no completó la descarga del CSV.")
        if not download.suggested_filename.lower().endswith(".csv"):
            raise ExportError("Avantio devolvió un archivo que no es CSV.")

        source: Path | None = None
        for _ in range(50):
            for file_path in reversed(completed_files):
                candidate = Path(file_path).resolve()
                try:
                    candidate.relative_to(download_dir.resolve())
                except ValueError:
                    continue
                if candidate.is_file():
                    source = candidate
                    break
            if source is None and download_dir is not None:
                candidates = [
                    path
                    for path in download_dir.iterdir()
                    if path.is_file() and path.suffix.lower() == ".csv"
                ]
                if len(candidates) == 1:
                    source = candidates[0]
            if source is not None:
                break
            await asyncio.sleep(0.1)

        if source is not None:
            shutil.copyfile(source, destination)
        else:
            # Playwright can copy the completed download when Chrome reports no CDP filePath.
            await download.save_as(str(destination))
        if not destination.is_file() or destination.stat().st_size == 0:
            raise ExportError("No se pudo guardar el CSV descargado.")
        if destination.stat().st_size > MAX_DOWNLOAD_BYTES:
            raise ExportError("El CSV supera el límite de 10 MB.")
    finally:
        if cdp is not None:
            try:
                await cdp.send("Browser.setDownloadBehavior", {"behavior": "default"})
            except PlaywrightError:
                pass
            try:
                await cdp.detach()
            except PlaywrightError:
                pass
        if download_dir is not None:
            resolved_download_dir = download_dir.resolve()
            if (
                resolved_download_dir.parent == import_root
                and resolved_download_dir.name.startswith("avantio-download-")
            ):
                shutil.rmtree(resolved_download_dir, ignore_errors=True)


async def export_reservations(output: Path, auto_login: AutoLogin | None = None) -> None:
    output = _resolve_output(output)
    auto_login = auto_login or AutoLogin(None)
    export_url = os.environ.get("AVANTIO_EXPORT_URL", "").strip()
    parsed_url = urlsplit(export_url)
    if parsed_url.scheme != "https" or parsed_url.hostname != "app.avantio.pro":
        raise ExportError("AVANTIO_EXPORT_URL debe apuntar a https://app.avantio.pro.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ExportError("El archivo temporal de salida ya existe.")

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.connect_over_cdp(CDP_ENDPOINT, timeout=10_000)
        except PlaywrightError as exc:
            raise ExportError(
                "Chrome dedicado de Avantio no está disponible en el puerto local 9222."
            ) from exc
        if not browser.contexts:
            raise ExportError("Chrome dedicado no tiene una sesión de navegador abierta.")
        context = browser.contexts[0]
        existing_pages = [
            page
            for page in context.pages
            if urlsplit(page.url).hostname == "app.avantio.pro"
        ]
        close_page_when_done = not existing_pages
        page = existing_pages[0] if existing_pages else await context.new_page()
        page.set_default_timeout(15_000)
        try:
            response = await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            if response is not None and response.status == 403:
                raise ExportError("Avantio bloqueó la página con HTTP 403.")
            if await _login_form_visible(page):
                await _sign_in_again(
                    page, auto_login, HOME_URL, "Avantio bloqueó la página con HTTP 403."
                )

            await _open_menu(page)
            await _click_visible_label(page, "Reservas", ("menuitem", "link", "button"))
            await _reveal_menu_entry(page, "Listado de reservas")
            await _click_visible_label(
                page, "Listado de reservas", ("menuitem", "link", "button")
            )

            # Restore the configured 14-day filter after opening the list through its menu.
            response = await page.goto(
                export_url,
                wait_until="domcontentloaded",
                timeout=60_000,
            )
            if response is not None and response.status == 403:
                raise ExportError("Avantio bloqueó el listado con HTTP 403.")
            if await _login_form_visible(page):
                await _sign_in_again(
                    page, auto_login, export_url, "Avantio bloqueó el listado con HTTP 403."
                )

            await _click_visible_label(page, "Más acciones", ("button", "link"))
            await _download(page, browser, output)
            # The session works again: a later expiry may sign in automatically once more.
            auto_login.clear()
        except PlaywrightTimeoutError as exc:
            raise ExportError("Avantio no respondió dentro del tiempo límite.") from exc
        except PlaywrightError as exc:
            raise ExportError("Playwright no pudo completar el flujo de exportación.") from exc
        finally:
            if close_page_when_done:
                try:
                    await page.close()
                except PlaywrightError:
                    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporta reservas desde Chrome dedicado")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    safe_output: Path | None = None
    try:
        safe_output = _resolve_output(args.output)
        auto_login = AutoLogin.from_environment()
        asyncio.run(export_reservations(safe_output, auto_login))
        if auto_login.renewed:
            print("Sesión de Avantio renovada automáticamente.")
        print("Exportación CSV completada.")
        return 0
    except ExportError as exc:
        if safe_output is not None:
            safe_output.unlink(missing_ok=True)
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        if safe_output is not None:
            safe_output.unlink(missing_ok=True)
        print(f"Error inesperado del exportador ({type(exc).__name__}).", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

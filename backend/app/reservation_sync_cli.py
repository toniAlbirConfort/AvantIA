from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from app.config import get_settings
from app.db import SessionLocal
from app.followups import followup_queue, store_followups
from app.models import ReservationSyncState, now
from app.planning import MAX_BYTES, commit_import
from app.reservation_sync import SYNC_STATE_KEY


def _state(db) -> ReservationSyncState:
    state = db.get(ReservationSyncState, SYNC_STATE_KEY)
    if state is None:
        state = ReservationSyncState(key=SYNC_STATE_KEY)
        db.add(state)
        db.flush()
    return state


def mark_running() -> None:
    with SessionLocal() as db:
        state = _state(db)
        state.status = "running"
        state.last_attempt_at = now()
        state.last_error = None
        db.commit()


def mark_failed(message: str) -> None:
    with SessionLocal() as db:
        state = _state(db)
        if state.last_attempt_at is None:
            state.last_attempt_at = now()
        state.status = "failed"
        state.last_error = message[:500]
        db.commit()


def set_interval(hours: int) -> None:
    if hours < 1 or hours > 168:
        raise ValueError("El intervalo debe estar entre 1 y 168 horas.")
    with SessionLocal() as db:
        state = _state(db)
        state.interval_hours = hours
        db.commit()


def _followup_path(filename: str, *, must_exist: bool) -> Path:
    import_root = Path(get_settings().avantio_import_dir).resolve()
    path = Path(filename).resolve(strict=must_exist)
    if (
        path.parent != import_root
        or not path.name.startswith("avantio-followup-")
        or path.suffix.lower() != ".json"
    ):
        raise ValueError("El archivo de seguimiento está fuera de la carpeta temporal.")
    return path


def write_followup_queue(mode: str, limit: int, filename: str) -> int:
    path = _followup_path(filename, must_exist=False)
    with SessionLocal() as db:
        items = followup_queue(db, mode=mode, limit=limit)
    path.write_text(json.dumps({"items": items}), encoding="utf-8")
    return len(items)


def read_followup_results(filename: str) -> dict:
    path = _followup_path(filename, must_exist=True)
    if path.stat().st_size > 2_000_000:
        raise ValueError("El archivo de resultados es demasiado grande.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("El archivo de resultados no es JSON válido.") from exc
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise ValueError("El archivo de resultados no tiene el formato esperado.")
    with SessionLocal() as db:
        return store_followups(db, [item for item in results if isinstance(item, dict)])


def import_reservations(filename: str) -> int:
    settings = get_settings()
    import_root = Path(settings.avantio_import_dir).resolve()
    path = Path(filename).resolve(strict=True)
    try:
        path.relative_to(import_root)
    except ValueError as exc:
        raise ValueError("El CSV está fuera de la carpeta temporal de importación.") from exc
    if not path.is_file() or path.suffix.lower() != ".csv":
        raise ValueError("El archivo descargado no es un CSV.")
    if path.stat().st_size == 0 or path.stat().st_size > MAX_BYTES:
        raise ValueError("El CSV está vacío o supera el límite de 10 MB.")

    raw = path.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    with SessionLocal() as db:
        try:
            batch = commit_import(
                db,
                dataset="reservations",
                raw=raw,
                filename=path.name,
                actor_user_id=None,
                expected_checksum=checksum,
                source="avantio_chrome",
            )
        except Exception:
            db.rollback()
            try:
                mark_failed("Falló la importación del CSV de Avantio.")
            except Exception:
                pass
            raise
        state = _state(db)
        if batch.status != "valid":
            message = (batch.error or "El CSV no pasó la validación.")[:500]
            state.status = "failed"
            state.last_error = message
            db.commit()
            raise ValueError(message)
        state.status = "succeeded"
        state.last_success_at = now()
        state.last_batch_id = batch.id
        state.row_count = batch.row_count
        state.last_error = None
        db.commit()
        return batch.row_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Operaciones de sincronización de reservas")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="Registrar un intento de sincronización")
    failed = commands.add_parser("fail", help="Registrar un error de sincronización")
    failed.add_argument("--message", required=True)
    interval = commands.add_parser("set-interval", help="Guardar el intervalo activo")
    interval.add_argument("hours", type=int)
    imported = commands.add_parser("import", help="Validar e importar un CSV descargado")
    imported.add_argument("filename")
    queue = commands.add_parser("followup-queue", help="Preparar las peticiones que leer")
    queue.add_argument("--mode", choices=("forward", "backfill"), required=True)
    queue.add_argument("--limit", type=int, required=True)
    queue.add_argument("--output", required=True)
    stored = commands.add_parser("followup-store", help="Guardar el seguimiento leído")
    stored.add_argument("filename")
    args = parser.parse_args()

    try:
        if args.command == "start":
            mark_running()
            return 0
        if args.command == "fail":
            mark_failed(args.message)
            return 0
        if args.command == "set-interval":
            set_interval(args.hours)
            return 0
        if args.command == "followup-queue":
            count = write_followup_queue(args.mode, args.limit, args.output)
            print(f"{count} peticiones por leer.")
            return 0
        if args.command == "followup-store":
            counts = read_followup_results(args.filename)
            print(
                f"Seguimiento de peticiones: {counts['read']} leídas, "
                f"{counts['changed']} con cambios, {counts['failed']} sin leer."
            )
            return 0
        rows = import_reservations(args.filename)
        print(f"CSV de Avantio importado correctamente ({rows} filas).")
        return 0
    except ValueError as exc:
        message = str(exc).strip() or "Error de importación."
        print(message[:500], file=sys.stderr)
        return 1
    except Exception as exc:
        message = f"Error interno de sincronización ({type(exc).__name__})."
        print(message[:500], file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

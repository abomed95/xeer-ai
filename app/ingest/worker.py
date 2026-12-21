"""File d'import de la Bibliothèque juridique (tâches de fond).

Un dépôt par l'interface crée une tâche `queued` (legal_ingestion_jobs) et
conserve le fichier (storage). Le pipeline (app/ingest/pipeline.py) est
ensuite exécuté HORS de la requête HTTP, selon LAW_INGEST_RUNNER :

  thread        : fil de fond dans le processus de l'API. Simple ; sur Cloud
                  Run, n'est fiable qu'avec le CPU toujours alloué
                  (--no-cpu-throttling), sinon l'instance est ralentie dès
                  la réponse envoyée.
  cloud_run_job : l'API déclenche le Cloud Run Job LAW_INGEST_JOB (même image,
                  `python -m app.ingest.worker --drain`), qui vide la file.
  external      : rien n'est déclenché ; un opérateur ou un planificateur lance
                  `python -m app.ingest.worker --drain`.

Prise de tâche par `FOR UPDATE SKIP LOCKED` : plusieurs workers peuvent tourner
sans traiter deux fois la même tâche. Une tâche `running` sans signe de vie
depuis LAW_INGEST_STALE_MINUTES est marquée `failed` (relançable).
"""
import argparse
import json
import logging
import sys
import threading

from app import config, database
from app.database import get_db
from app.ingest import formats
from app.ingest.pipeline import IngestError, check_content, check_meta, process, sha256_bytes
from app.rag import law_store, storage

log = logging.getLogger("xeer.law.worker")
STALE_MINUTES = 30
_drain_lock = threading.Lock()


class DuplicateUpload(Exception):
    def __init__(self, job: dict, existing: dict) -> None:
        super().__init__("doublon")
        self.job, self.existing = job, existing


def _job_row(row) -> dict:
    return law_store._row(row)


def enqueue(*, filename: str, data: bytes, meta: law_store.DocumentMeta, actor: str,
            version_label: str | None = None, allow_ocr: bool = True) -> dict:
    """Contrôles rapides, conservation du fichier, création de la tâche.

    Un doublon (même SHA-256 qu'une version existante ou qu'un import en cours)
    est enregistré comme tâche `duplicate` (compté) et lève DuplicateUpload.
    """
    law_store.require_postgres()
    check_meta(meta)
    ext = check_content(filename, data, config.LAW_MAX_FILE_MB)
    checksum = sha256_bytes(data)
    meta_json = json.dumps(meta.__dict__, ensure_ascii=False)
    with get_db() as db:
        # Verrou consultatif par empreinte : deux dépôts simultanés du même
        # fichier ne créent pas deux tâches.
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (checksum,))
        existing = law_store.find_version_by_checksum(checksum)
        active = None
        if existing is None:
            row = db.execute(
                "SELECT id, status, document_id FROM legal_ingestion_jobs WHERE checksum = ? "
                "AND status IN ('queued', 'running') ORDER BY id LIMIT 1", (checksum,)).fetchone()
            active = dict(row) if row else None
        if existing or active:
            job_id = db.execute(
                "INSERT INTO legal_ingestion_jobs (status, document_id, original_filename, "
                "file_format, checksum, file_size, meta, version_label, allow_ocr, created_by, "
                "duplicate_of, finished_at, error) VALUES ('duplicate', ?, ?, ?, ?, ?, ?::jsonb, "
                "?, ?, ?, ?, now(), ?)",
                (meta.document_id, filename, ext.lstrip("."), checksum, len(data), meta_json,
                 version_label, allow_ocr, actor, existing["id"] if existing else None,
                 "Fichier déjà présent dans le corpus." if existing
                 else f"Import déjà en cours (tâche {active['id']}).")).lastrowid
            job = {"id": job_id, "status": "duplicate", "checksum": checksum}
            raise_after = DuplicateUpload(job, existing or {"job_id": active["id"],
                                                            "document_id": active["document_id"]})
        else:
            raise_after = None
    if raise_after:
        raise raise_after

    key = storage.get_storage().put(storage.storage_key(meta.document_id, checksum, ext), data,
                                    checksum=checksum, content_type=formats.FORMATS[ext],
                                    actor=actor)
    with get_db() as db:
        job_id = db.execute(
            "INSERT INTO legal_ingestion_jobs (status, document_id, original_filename, "
            "file_format, checksum, file_size, storage_key, meta, version_label, allow_ocr, "
            "created_by) VALUES ('queued', ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?)",
            (meta.document_id, filename, ext.lstrip("."), checksum, len(data), key, meta_json,
             version_label, allow_ocr, actor)).lastrowid
    return {"id": job_id, "status": "queued", "checksum": checksum, "storage_key": key}


def fail_stale(minutes: int = STALE_MINUTES) -> int:
    with get_db() as db:
        return db.execute(
            "UPDATE legal_ingestion_jobs SET status = 'failed', finished_at = now(), "
            "error_stage = COALESCE(error_stage, 'interrupted'), "
            "error = 'Import interrompu (instance arrêtée ou délai dépassé) : relancer.' "
            "WHERE status = 'running' AND heartbeat_at < now() - make_interval(mins => ?)",
            (minutes,)).rowcount


def claim_next() -> dict | None:
    with get_db() as db:
        row = db.execute(
            "UPDATE legal_ingestion_jobs SET status = 'running', started_at = now(), "
            "heartbeat_at = now(), attempts = attempts + 1, error = NULL, error_stage = NULL "
            "WHERE id = (SELECT id FROM legal_ingestion_jobs WHERE status = 'queued' "
            "ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *").fetchone()
    return _job_row(row) if row else None


def _heartbeat(job_id: int, stage: str) -> None:
    with get_db() as db:
        db.execute("UPDATE legal_ingestion_jobs SET heartbeat_at = now(), "
                   "report = COALESCE(report, '{}'::jsonb) || jsonb_build_object('stage', ?::text) "
                   "WHERE id = ?", (stage, job_id))


def _finish(job_id: int, **fields) -> None:
    sets = ", ".join(f"{k} = ?" + ("::jsonb" if k == "report" else "") for k in fields)
    values = [json.dumps(v, ensure_ascii=False, default=str) if k == "report" else v
              for k, v in fields.items()]
    with get_db() as db:
        db.execute(f"UPDATE legal_ingestion_jobs SET {sets}, finished_at = now() WHERE id = ?",
                   (*values, job_id))


def process_job(job: dict, *, embedder=None, detector="default") -> dict:
    job_id = job["id"]
    meta_fields = job["meta"] if isinstance(job["meta"], dict) else json.loads(job["meta"])
    try:
        meta = law_store.DocumentMeta(**meta_fields)
        data = storage.get_storage().get(job["storage_key"])
        if sha256_bytes(data) != job["checksum"]:
            raise IngestError("Fichier stocké altéré (empreinte différente).", stage="storage")
        result = process(filename=job["original_filename"], data=data, meta=meta,
                         actor=job["created_by"], version_label=job["version_label"],
                         storage_key=job["storage_key"], allow_ocr=job["allow_ocr"],
                         embedder=embedder, detector=detector,
                         progress=lambda stage: _heartbeat(job_id, stage))
    except IngestError as exc:
        _finish(job_id, status="failed", error=str(exc), error_stage=exc.stage)
        return {"id": job_id, "status": "failed", "error": str(exc)}
    except (law_store.LawStoreError, storage.StorageError, ValueError) as exc:
        _finish(job_id, status="failed", error=str(exc), error_stage="store")
        return {"id": job_id, "status": "failed", "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        if getattr(exc, "sqlstate", None) == "23505":  # course sur l'empreinte (UNIQUE)
            existing = law_store.find_version_by_checksum(job["checksum"])
            _finish(job_id, status="duplicate", error="Fichier déjà présent dans le corpus.",
                    duplicate_of=existing["id"] if existing else None)
            return {"id": job_id, "status": "duplicate"}
        log.exception("Import %s : erreur interne", job_id)
        # Le détail technique reste dans le journal, pas dans l'interface.
        _finish(job_id, status="failed", error=f"Erreur interne ({type(exc).__name__}).",
                error_stage="internal")
        return {"id": job_id, "status": "failed"}
    _finish(job_id, status="done", version_id=result["version_id"], report=result["report"])
    return {"id": job_id, "status": "done", "version_id": result["version_id"]}


def drain(*, embedder=None, detector="default", max_jobs: int | None = None) -> list[dict]:
    """Traite les tâches en file jusqu'à épuisement."""
    done = []
    fail_stale()
    while max_jobs is None or len(done) < max_jobs:
        job = claim_next()
        if job is None:
            break
        log.info("Import %s (%s) : début", job["id"], job["original_filename"])
        done.append(process_job(job, embedder=embedder, detector=detector))
    return done


def retry(job_id: int, actor: str) -> dict:
    with get_db() as db:
        n = db.execute(
            "UPDATE legal_ingestion_jobs SET status = 'queued', error = NULL, error_stage = NULL, "
            "started_at = NULL, finished_at = NULL, heartbeat_at = NULL "
            "WHERE id = ? AND status = 'failed' AND storage_key IS NOT NULL", (job_id,)).rowcount
    if not n:
        raise law_store.LawStoreError("Seul un import en échec peut être relancé.")
    log.info("Import %s relancé par %s", job_id, actor)
    return {"id": job_id, "status": "queued"}


def list_jobs(limit: int = 50) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT id, status, document_id, original_filename, file_format, file_size, "
            "checksum, version_id, duplicate_of, error, error_stage, attempts, created_by, "
            "created_at, started_at, finished_at, report->>'stage' AS stage "
            "FROM legal_ingestion_jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_job_row(r) for r in rows]


# --------------------------------------------------------------------------
# Déclenchement
# --------------------------------------------------------------------------
def _drain_in_thread() -> None:
    if not _drain_lock.acquire(blocking=False):
        return   # un fil vide déjà la file : il prendra la nouvelle tâche
    try:
        drain()
    except Exception:  # noqa: BLE001
        log.exception("Fil d'import : erreur")
    finally:
        _drain_lock.release()


def trigger_cloud_run_job(session=None) -> None:
    import requests

    from app.llm.gcp_auth import access_token

    if not (config.GCP_PROJECT_ID and config.LAW_INGEST_JOB):
        raise RuntimeError("GCP_PROJECT_ID et LAW_INGEST_JOB requis pour le runner cloud_run_job.")
    url = (f"https://run.googleapis.com/v2/projects/{config.GCP_PROJECT_ID}/locations/"
           f"{config.GCP_REGION}/jobs/{config.LAW_INGEST_JOB}:run")
    http = session or requests
    resp = http.post(url, headers={"Authorization": f"Bearer {access_token()}"}, json={},
                     timeout=15)
    resp.raise_for_status()


def kick() -> str:
    """Démarre le traitement de la file selon LAW_INGEST_RUNNER. Ne lève jamais :
    la tâche reste en file et peut être relancée."""
    runner = config.LAW_INGEST_RUNNER
    try:
        if runner == "thread":
            threading.Thread(target=_drain_in_thread, name="law-ingest", daemon=True).start()
        elif runner == "cloud_run_job":
            trigger_cloud_run_job()
        elif runner != "external":
            log.error("LAW_INGEST_RUNNER inconnu : %s", runner)
    except Exception:  # noqa: BLE001
        log.exception("Déclenchement de l'import (%s) impossible", runner)
        return "not_started"
    return runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingest.worker",
                                     description="Traite la file d'import du corpus djibouti_law.")
    parser.add_argument("--drain", action="store_true", help="vider la file puis quitter")
    parser.add_argument("--max-jobs", type=int)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    try:
        law_store.require_postgres()
        results = drain(max_jobs=args.max_jobs) if args.drain else []
        print(json.dumps(results, ensure_ascii=False, default=str))
        # Un import en échec est visible dans l'interface ; ce n'est pas un échec du job.
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    finally:
        database.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())

import io
import json
import logging
import posixpath
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

import anthropic
from celery import Celery, chord
from celery.exceptions import MaxRetriesExceededError, Retry
from sqlalchemy import func

from app.config import settings
from app.database import SessionLocal
from app.models import File, FileStatus, Job, JobStatus
from app.services.classifier import classify_text
from app.services.extractor import detect_mime_type, extract
from app.services.storage import storage_service

logger = logging.getLogger(__name__)

celery_app = Celery(
    "file-split-api",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    beat_schedule={
        "reap-stuck-jobs": {
            "task": "reap_stuck_jobs",
            "schedule": 600,  # every 10 minutes
        },
    },
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Job setup — downloads ZIP, stages files to MinIO, dispatches chord
# ---------------------------------------------------------------------------

@celery_app.task(name="process_job")
def process_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            logger.error("Job %s not found", job_id)
            return

        job.status = JobStatus.processing
        job.updated_at = _now()
        db.commit()

        if not job.zip_storage_path:
            job.status = JobStatus.failed
            job.error_message = "No ZIP storage path recorded for job"
            job.updated_at = _now()
            db.commit()
            return

        try:
            zip_data = storage_service.download(job.zip_storage_path)
        except Exception as e:
            job.status = JobStatus.failed
            job.error_message = f"Failed to download ZIP from storage: {e}"
            job.updated_at = _now()
            db.commit()
            return

        try:
            with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
                # Collect (display_name, raw_bytes) for all leaf files,
                # expanding nested ZIPs exactly one level deep.
                flat: list[tuple[str, bytes]] = []
                for entry in zf.infolist():
                    if entry.is_dir():
                        continue
                    data = zf.read(entry.filename)
                    if entry.filename.lower().endswith(".zip") and data:
                        try:
                            with zipfile.ZipFile(io.BytesIO(data)) as inner:
                                for inner_entry in inner.infolist():
                                    if not inner_entry.is_dir():
                                        flat.append((
                                            f"{entry.filename}/{inner_entry.filename}",
                                            inner.read(inner_entry.filename),
                                        ))
                        except zipfile.BadZipFile:
                            flat.append((entry.filename, data))  # treat as regular file
                    else:
                        flat.append((entry.filename, data))

                if not flat:
                    job.status = JobStatus.failed
                    job.error_message = "No files found in ZIP"
                    job.updated_at = _now()
                    db.commit()
                    return

                file_ids: list[str] = []
                for display_name, file_data in flat:
                    f = File(job_id=job.id, filename=display_name, status=FileStatus.pending)
                    db.add(f)
                    db.flush()  # assigns f.id

                    try:
                        if not file_data:
                            f.status = FileStatus.not_readable
                            f.readability = 0.0
                            f.error_reason = "Empty file"
                        else:
                            mime_type = detect_mime_type(file_data)
                            safe_name = posixpath.normpath(display_name).lstrip("/")
                            storage_path = f"{settings.storage_prefix}/{job.id}/files/{safe_name}"
                            storage_service.upload(file_data, storage_path, mime_type)
                            f.mime_type = mime_type
                            f.storage_path = storage_path
                    except Exception as e:
                        logger.exception("Failed to stage file %s", display_name)
                        f.status = FileStatus.failed
                        f.readability = 0.0
                        f.error_reason = f"Staging error: {e}"

                    file_ids.append(str(f.id))

                job.file_count = len(file_ids)

                # Set initial counts for files resolved during staging
                job.completed_count = db.query(func.count(File.id)).filter(
                    File.job_id == job.id,
                    File.status == FileStatus.not_readable,
                ).scalar() or 0
                job.failed_count = db.query(func.count(File.id)).filter(
                    File.job_id == job.id,
                    File.status == FileStatus.failed,
                ).scalar() or 0

                db.commit()

        except zipfile.BadZipFile as e:
            job.status = JobStatus.failed
            job.error_message = f"Invalid or corrupt ZIP file: {e}"
            job.updated_at = _now()
            db.commit()
            return

        chord(
            [process_file.si(fid) for fid in file_ids],
            finalize_job.s(job_id),
        ).apply_async()

    except Exception as e:
        logger.exception("Unexpected error setting up job %s", job_id)
        try:
            job = db.query(Job).filter(Job.id == job_id).first()
            if job:
                job.status = JobStatus.failed
                job.error_message = str(e)
                job.updated_at = _now()
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Per-file processing — extract, classify, forward
# ---------------------------------------------------------------------------

@celery_app.task(name="process_file", bind=True, max_retries=2)
def process_file(self, file_id: str) -> None:
    db = SessionLocal()
    file_model: File | None = None
    try:
        file_model = db.query(File).filter(File.id == file_id).first()
        if not file_model:
            logger.error("File %s not found", file_id)
            return

        # Already resolved during staging (empty file or staging error)
        if file_model.status in (FileStatus.not_readable, FileStatus.failed):
            return

        file_model.status = FileStatus.processing
        file_model.updated_at = _now()
        db.commit()

        if not file_model.storage_path:
            raise ValueError("File has no storage path")

        file_data = storage_service.download(file_model.storage_path)
        text, readability, error_reason = extract(file_data, file_model.mime_type or "")
        file_model.readability = readability
        file_model.extracted_text = text
        file_model.error_reason = error_reason

        if text is not None and readability >= settings.readability_threshold:
            file_model.status = FileStatus.readable

            try:
                verdict = classify_text(text)
            except anthropic.APIStatusError as exc:
                # Retry on Anthropic server errors; SDK already handles rate limits
                try:
                    raise self.retry(exc=exc, countdown=5 * (2 ** self.request.retries))
                except MaxRetriesExceededError:
                    raise ValueError(f"Classification failed after retries: {exc}") from exc

            file_model.is_verdict = verdict["is_verdict"]
            file_model.verdict_label = verdict["label"]
            file_model.verdict_reason = verdict["confidence_reason"]

            if verdict["is_verdict"] and settings.downstream_url:
                try:
                    _forward_verdict(text, file_model.filename, settings.downstream_url)
                except urllib.error.HTTPError as e:
                    note = f" [forwarding failed: HTTP {e.code} {e.reason}]"
                    logger.error("Downstream HTTP error for %s: %s %s", file_model.filename, e.code, e.reason)
                    file_model.verdict_reason = (file_model.verdict_reason or "") + note
                except Exception as e:
                    note = f" [forwarding failed: {e}]"
                    logger.error("Failed to forward verdict %s: %s", file_model.filename, e)
                    file_model.verdict_reason = (file_model.verdict_reason or "") + note
        else:
            file_model.status = FileStatus.not_readable

        # Atomically increment the appropriate job counter for live progress
        if file_model.status in (FileStatus.readable, FileStatus.not_readable):
            db.query(Job).filter(Job.id == file_model.job_id).update(
                {"completed_count": Job.completed_count + 1, "updated_at": _now()}
            )
        else:
            db.query(Job).filter(Job.id == file_model.job_id).update(
                {"failed_count": Job.failed_count + 1, "updated_at": _now()}
            )

    except Retry:
        raise  # let Celery handle retry scheduling
    except Exception as e:
        logger.exception("Error processing file %s", file_id)
        if file_model is not None:
            file_model.status = FileStatus.failed
            file_model.error_reason = str(e)
            file_model.readability = 0.0
            db.query(Job).filter(Job.id == file_model.job_id).update(
                {"failed_count": Job.failed_count + 1, "updated_at": _now()}
            )
    finally:
        if file_model is not None:
            file_model.updated_at = _now()
        db.commit()
        db.close()


# ---------------------------------------------------------------------------
# Chord callback — sets authoritative final counts and job status
# ---------------------------------------------------------------------------

@celery_app.task(name="finalize_job")
def finalize_job(results: list, job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            logger.error("Job %s not found during finalization", job_id)
            return

        completed = db.query(func.count(File.id)).filter(
            File.job_id == job.id,
            File.status.in_([FileStatus.readable, FileStatus.not_readable]),
        ).scalar() or 0

        failed = db.query(func.count(File.id)).filter(
            File.job_id == job.id,
            File.status == FileStatus.failed,
        ).scalar() or 0

        job.completed_count = completed
        job.failed_count = failed

        if failed == 0:
            job.status = JobStatus.done
        elif completed > 0:
            job.status = JobStatus.partial
        else:
            job.status = JobStatus.failed

        job.updated_at = _now()
        db.commit()
        logger.info(
            "Job %s finalized: status=%s completed=%d failed=%d",
            job_id, job.status, completed, failed,
        )
    except Exception:
        logger.exception("Error finalizing job %s", job_id)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Periodic task — reap jobs stuck in processing (worker crash recovery)
# ---------------------------------------------------------------------------

@celery_app.task(name="reap_stuck_jobs")
def reap_stuck_jobs() -> None:
    db = SessionLocal()
    try:
        cutoff = _now() - timedelta(minutes=30)
        stuck = db.query(Job).filter(
            Job.status == JobStatus.processing,
            Job.updated_at < cutoff,
        ).all()
        for job in stuck:
            job.status = JobStatus.failed
            job.error_message = "Job timed out — worker may have crashed"
            job.updated_at = _now()
        db.commit()
        if stuck:
            logger.warning("Reaped %d stuck job(s)", len(stuck))
    except Exception:
        logger.exception("Error reaping stuck jobs")
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _forward_verdict(text: str, filename: str, url: str) -> None:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"downstream_url has invalid scheme: {url!r}")

    payload = json.dumps({"text": text, "label": filename}).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        logger.info("Forwarded verdict %s → %s %s", filename, url, resp.status)

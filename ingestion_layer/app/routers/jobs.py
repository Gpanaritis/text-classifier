import io
import zipfile
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.exceptions import FileNotFound, JobNotFound
from app.models import File as FileModel, Job
from app.schemas import FileListResponse, FileResponse, JobListResponse, JobResponse
from app.services.storage import storage_service
from app.worker import process_job

router = APIRouter(prefix="/jobs", tags=["jobs"])

_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB

_404_job = {404: {"description": "Job not found"}}


@router.post(
    "",
    status_code=201,
    response_model=JobResponse,
    summary="Submit a ZIP archive for processing",
    description=(
        "Upload a ZIP archive as `multipart/form-data`. "
        "The archive is stored in object storage and a Celery worker unpacks it, "
        "extracts text from each file, and classifies readable files as Greek court verdicts. "
        "Returns immediately with a `job_id` — poll `GET /jobs/{job_id}` to track progress."
    ),
    responses={
        201: {"description": "Job created and queued for processing"},
        400: {"description": "Uploaded file is not a valid ZIP archive"},
        413: {"description": "File exceeds the 100 MB size limit"},
    },
)
async def create_job(
    file: UploadFile = File(..., description="ZIP archive or any single file to process"),
    db: Session = Depends(get_db),
) -> JobResponse:
    data = await file.read()

    if len(data) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the 100 MB size limit")

    if not zipfile.is_zipfile(io.BytesIO(data)):
        # Wrap the single file in a ZIP so the rest of the pipeline is unchanged
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(file.filename or "upload", data)
        data = buf.getvalue()

    job = Job()
    db.add(job)
    db.flush()

    storage_path = f"{settings.storage_prefix}/{job.id}/source.zip"
    storage_service.upload(data, storage_path, "application/zip")
    job.zip_storage_path = storage_path
    db.commit()

    process_job.delay(str(job.id))

    return JobResponse.from_model(job)


@router.get(
    "",
    response_model=JobListResponse,
    summary="List all jobs",
)
def list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1),
    db: Session = Depends(get_db),
) -> JobListResponse:
    total = db.query(Job).count()
    jobs = (
        db.query(Job)
        .order_by(Job.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return JobListResponse(page=page, page_size=page_size, total=total, jobs=[JobResponse.from_model(j) for j in jobs])


@router.get(
    "/{job_id}",
    response_model=JobResponse,
    summary="Get job status",
    description=(
        "Returns the current status and file counts for a job. "
        "Poll this endpoint until `status` is one of: `done`, `partial`, or `failed`."
    ),
    responses=_404_job,
)
def get_job(job_id: UUID, db: Session = Depends(get_db)) -> JobResponse:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise JobNotFound(str(job_id))
    return JobResponse.from_model(job)


@router.get(
    "/{job_id}/files",
    response_model=FileListResponse,
    summary="List files in a job",
    description=(
        "Returns a paginated list of file records for the given job. "
        "Files processed so far are returned even while the job is still running."
    ),
    responses=_404_job,
)
def list_files(
    job_id: UUID,
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(50, ge=1, description="Results per page"),
    db: Session = Depends(get_db),
) -> FileListResponse:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise JobNotFound(str(job_id))

    total = db.query(FileModel).filter(FileModel.job_id == job_id).count()
    files = (
        db.query(FileModel)
        .filter(FileModel.job_id == job_id)
        .order_by(FileModel.created_at)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return FileListResponse(
        job_id=job_id,
        page=page,
        page_size=page_size,
        total=total,
        files=[FileResponse.from_model(f) for f in files],
    )


@router.get(
    "/{job_id}/files/{file_id}",
    response_model=FileResponse,
    summary="Get a single file result",
    description="Returns extraction results and verdict classification for one file.",
    responses={404: {"description": "Job or file not found"}},
)
def get_file(job_id: UUID, file_id: UUID, db: Session = Depends(get_db)) -> FileResponse:
    f = db.query(FileModel).filter(FileModel.id == file_id, FileModel.job_id == job_id).first()
    if not f:
        raise FileNotFound(str(file_id))
    return FileResponse.from_model(f)

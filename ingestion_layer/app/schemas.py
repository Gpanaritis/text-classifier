from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models import FileStatus, JobStatus

_JOB_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
_FILE_ID = "7c9e6679-7425-40de-944b-e07fc1f90ae7"


class JobResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "job_id": _JOB_ID,
                "status": "done",
                "file_count": 3,
                "completed_count": 2,
                "failed_count": 1,
                "error_message": None,
                "created_at": "2024-01-15T10:30:00Z",
                "updated_at": "2024-01-15T10:30:45Z",
            }
        }
    )

    job_id: UUID = Field(description="Unique identifier for the job.")
    status: JobStatus = Field(description="Current processing status of the job.")
    file_count: int = Field(description="Total number of files found in the ZIP archive.")
    completed_count: int = Field(description="Number of files successfully processed.")
    failed_count: int = Field(description="Number of files that failed processing.")
    error_message: str | None = Field(description="Error detail if the job itself failed (e.g. corrupt ZIP).")
    created_at: datetime = Field(description="Timestamp when the job was created.")
    updated_at: datetime = Field(description="Timestamp of the most recent status update.")

    @classmethod
    def from_model(cls, job) -> "JobResponse":
        return cls(
            job_id=job.id,
            status=job.status,
            file_count=job.file_count,
            completed_count=job.completed_count,
            failed_count=job.failed_count,
            error_message=job.error_message,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class FileResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "file_id": _FILE_ID,
                "job_id": _JOB_ID,
                "filename": "απόφαση_2024.pdf",
                "mime_type": "application/pdf",
                "status": "readable",
                "readability": 0.95,
                "extracted_text": "ΜΟΝΟΜΕΛΕΣ ΠΡΩΤΟΔΙΚΕΙΟ ΑΘΗΝΩΝ...",
                "error_reason": None,
                "is_verdict": True,
                "verdict_label": "GREEK_COURT_VERDICT",
                "verdict_reason": "Contains court name, case number, and operative section (ΑΠΟΦΑΣΙΖΕΙ).",
                "created_at": "2024-01-15T10:30:05Z",
                "updated_at": "2024-01-15T10:30:40Z",
            }
        }
    )

    file_id: UUID = Field(description="Unique identifier for the file.")
    job_id: UUID = Field(description="ID of the parent job.")
    filename: str = Field(description="Original filename as found in the ZIP archive.")
    mime_type: str | None = Field(description="Detected MIME type of the file.")
    status: FileStatus = Field(description="Processing status of this file.")
    readability: float | None = Field(description="Text extraction confidence score (0.0–1.0).")
    extracted_text: str | None = Field(description="Extracted text content; null if the file is not readable.")
    error_reason: str | None = Field(description="Human-readable reason if extraction failed or file is not readable.")
    is_verdict: bool | None = Field(description="Whether Claude classified this as a Greek court verdict.")
    verdict_label: str | None = Field(description="`GREEK_COURT_VERDICT` if `is_verdict` is true, otherwise null.")
    verdict_reason: str | None = Field(description="Claude's explanation for the verdict classification.")
    created_at: datetime = Field(description="Timestamp when the file record was created.")
    updated_at: datetime = Field(description="Timestamp of the most recent update to this file record.")

    @classmethod
    def from_model(cls, f) -> "FileResponse":
        return cls(
            file_id=f.id,
            job_id=f.job_id,
            filename=f.filename,
            mime_type=f.mime_type,
            status=f.status,
            readability=f.readability,
            extracted_text=f.extracted_text,
            error_reason=f.error_reason,
            is_verdict=f.is_verdict,
            verdict_label=f.verdict_label,
            verdict_reason=f.verdict_reason,
            created_at=f.created_at,
            updated_at=f.updated_at,
        )


class JobListResponse(BaseModel):
    page: int
    page_size: int
    total: int
    jobs: list[JobResponse]


class FileListResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "job_id": _JOB_ID,
                "page": 1,
                "page_size": 50,
                "total": 3,
                "files": [],
            }
        }
    )

    job_id: UUID = Field(description="ID of the job.")
    page: int = Field(description="Current page number (1-indexed).")
    page_size: int = Field(description="Number of results per page.")
    total: int = Field(description="Total number of files in this job.")
    files: list[FileResponse] = Field(description="File records for the current page.")

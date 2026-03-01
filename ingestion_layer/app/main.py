import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers.jobs import router as jobs_router
from app.services.storage import storage_service

logger = logging.getLogger(__name__)

_DESCRIPTION = """
Async document processing service for bulk text extraction and classification.

Upload a ZIP archive and the service will:

1. Store the raw archive in object storage
2. Unpack it and create a tracking record for each contained file
3. Extract text from each file (PDF, DOCX, XLSX, images, HTML, plain text)
4. Classify readable files as **Greek court verdicts** (δικαστικές αποφάσεις) using Claude AI

Processing happens asynchronously via Celery workers. Submit a job, receive a
`job_id` immediately, then poll `GET /jobs/{job_id}` until the status reaches a
terminal state: `done`, `partial`, or `failed`.
"""

_TAGS = [
    {
        "name": "jobs",
        "description": "Submit ZIP archives, poll job status, and retrieve per-file extraction results.",
    },
    {
        "name": "health",
        "description": "Service liveness check.",
    },
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    for attempt in range(1, 6):
        try:
            storage_service.ensure_bucket()
            break
        except Exception as e:
            if attempt == 5:
                logger.error("Could not initialise MinIO bucket after 5 attempts: %s", e)
            else:
                logger.warning("MinIO not ready (attempt %d/5): %s — retrying in 3s", attempt, e)
                time.sleep(3)
    yield
    


app = FastAPI(
    title="File Split API",
    description=_DESCRIPTION,
    version="0.1.0",
    openapi_tags=_TAGS,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(jobs_router)


@app.get("/health", tags=["health"], summary="Health check")
def health() -> dict:
    return {"status": "ok"}



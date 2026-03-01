import io
import uuid
import zipfile
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.models import File, FileStatus, Job, JobStatus


def make_zip(files: dict | None = None) -> bytes:
    """Create an in-memory ZIP archive."""
    if files is None:
        files = {"test.txt": b"Hello World"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode()
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.fixture
def sample_zip() -> bytes:
    return make_zip()


@pytest.fixture
def sample_job() -> Job:
    job = Job()
    job.id = uuid.uuid4()
    job.status = JobStatus.queued
    job.file_count = 0
    job.completed_count = 0
    job.failed_count = 0
    job.zip_storage_path = "jobs/abc/source.zip"
    job.error_message = None
    job.created_at = datetime(2024, 1, 1, tzinfo=timezone.utc)
    job.updated_at = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return job


@pytest.fixture
def sample_file(sample_job) -> File:
    f = File()
    f.id = uuid.uuid4()
    f.job_id = sample_job.id
    f.filename = "verdict.txt"
    f.mime_type = "text/plain"
    f.storage_path = "jobs/abc/files/verdict.txt"
    f.status = FileStatus.readable
    f.readability = 0.95
    f.extracted_text = "ΑΠΟΦΑΣΗ - Greek court verdict text"
    f.error_reason = None
    f.is_verdict = True
    f.verdict_label = "GREEK_COURT_VERDICT"
    f.verdict_reason = "Contains court verdict indicators"
    f.created_at = datetime(2024, 1, 1, tzinfo=timezone.utc)
    f.updated_at = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return f


@pytest.fixture
def mock_db():
    """Mock DB session that applies SQLAlchemy column defaults on flush."""
    db = MagicMock()
    _pending: list = []

    def _add(obj):
        _pending.append(obj)

    def _flush():
        now = datetime.now(timezone.utc)
        for obj in _pending:
            if isinstance(obj, Job):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.status is None:
                    obj.status = JobStatus.queued
                if obj.file_count is None:
                    obj.file_count = 0
                if obj.completed_count is None:
                    obj.completed_count = 0
                if obj.failed_count is None:
                    obj.failed_count = 0
                if obj.created_at is None:
                    obj.created_at = now
                if obj.updated_at is None:
                    obj.updated_at = now
        _pending.clear()

    db.add.side_effect = _add
    db.flush.side_effect = _flush
    return db


@pytest.fixture
def client(mock_db):
    app.dependency_overrides[get_db] = lambda: mock_db
    with patch("app.main.storage_service") as mock_storage:
        mock_storage.ensure_bucket.return_value = None
        with TestClient(app) as c:
            yield c
    app.dependency_overrides.clear()

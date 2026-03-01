import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.models import File, FileStatus, Job, JobStatus
from tests.conftest import make_zip


class TestHealth:
    def test_returns_ok(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


class TestCreateJob:
    def test_valid_zip_creates_job(self, client, mock_db, sample_zip):
        with patch("app.routers.jobs.storage_service") as mock_storage, \
             patch("app.routers.jobs.process_job") as mock_task:
            mock_storage.upload.return_value = None
            mock_task.delay.return_value = None

            response = client.post(
                "/jobs",
                files={"file": ("archive.zip", sample_zip, "application/zip")},
            )

        assert response.status_code == 201
        data = response.json()
        assert "job_id" in data
        assert data["status"] == "queued"
        assert data["file_count"] == 0
        mock_task.delay.assert_called_once()

    def test_rejects_non_zip_file(self, client):
        response = client.post(
            "/jobs",
            files={"file": ("doc.txt", b"not a zip at all", "text/plain")},
        )
        assert response.status_code == 400

    def test_rejects_file_over_100mb(self, client):
        oversized = b"x" * (101 * 1024 * 1024)
        response = client.post(
            "/jobs",
            files={"file": ("big.zip", oversized, "application/zip")},
        )
        assert response.status_code == 413

    def test_uploads_zip_to_storage(self, client, mock_db, sample_zip):
        with patch("app.routers.jobs.storage_service") as mock_storage, \
             patch("app.routers.jobs.process_job"):
            mock_storage.upload.return_value = None

            client.post(
                "/jobs",
                files={"file": ("archive.zip", sample_zip, "application/zip")},
            )

            mock_storage.upload.assert_called_once()
            call_args = mock_storage.upload.call_args
            assert call_args.args[0] == sample_zip
            assert call_args.args[2] == "application/zip"


class TestListJobs:
    def test_returns_empty_list(self, client, mock_db):
        mock_db.query.return_value.count.return_value = 0
        mock_db.query.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = []

        response = client.get("/jobs")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 0
        assert data["jobs"] == []
        assert data["page"] == 1
        assert data["page_size"] == 20

    def test_returns_jobs(self, client, mock_db, sample_job):
        mock_db.query.return_value.count.return_value = 1
        mock_db.query.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [sample_job]

        response = client.get("/jobs")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["jobs"]) == 1
        assert data["jobs"][0]["job_id"] == str(sample_job.id)
        assert data["jobs"][0]["status"] == "queued"

    def test_pagination_params_forwarded(self, client, mock_db):
        mock_db.query.return_value.count.return_value = 0
        mock_db.query.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = []

        response = client.get("/jobs?page=3&page_size=10")

        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 3
        assert data["page_size"] == 10

    def test_invalid_page_size_rejected(self, client, mock_db):
        response = client.get("/jobs?page_size=0")
        assert response.status_code == 422

    def test_page_size_over_100_rejected(self, client, mock_db):
        response = client.get("/jobs?page_size=101")
        assert response.status_code == 422


class TestGetJob:
    def test_returns_job(self, client, mock_db, sample_job):
        mock_db.query.return_value.filter.return_value.first.return_value = sample_job

        response = client.get(f"/jobs/{sample_job.id}")

        assert response.status_code == 200
        data = response.json()
        assert data["job_id"] == str(sample_job.id)
        assert data["status"] == "queued"

    def test_returns_404_for_unknown_id(self, client, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        response = client.get(f"/jobs/{uuid.uuid4()}")

        assert response.status_code == 404


class TestListFiles:
    def test_returns_files_for_job(self, client, mock_db, sample_job, sample_file):
        job_q = MagicMock()
        file_count_q = MagicMock()
        file_list_q = MagicMock()
        mock_db.query.side_effect = [job_q, file_count_q, file_list_q]

        job_q.filter.return_value.first.return_value = sample_job
        file_count_q.filter.return_value.count.return_value = 1
        file_list_q.filter.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [sample_file]

        response = client.get(f"/jobs/{sample_job.id}/files")

        assert response.status_code == 200
        data = response.json()
        assert data["job_id"] == str(sample_job.id)
        assert data["total"] == 1
        assert len(data["files"]) == 1
        assert data["files"][0]["file_id"] == str(sample_file.id)
        assert data["files"][0]["filename"] == "verdict.txt"

    def test_returns_404_for_unknown_job(self, client, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        response = client.get(f"/jobs/{uuid.uuid4()}/files")

        assert response.status_code == 404

    def test_pagination_params(self, client, mock_db, sample_job):
        job_q = MagicMock()
        file_count_q = MagicMock()
        file_list_q = MagicMock()
        mock_db.query.side_effect = [job_q, file_count_q, file_list_q]

        job_q.filter.return_value.first.return_value = sample_job
        file_count_q.filter.return_value.count.return_value = 0
        file_list_q.filter.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = []

        response = client.get(f"/jobs/{sample_job.id}/files?page=2&page_size=10")

        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 2
        assert data["page_size"] == 10


class TestGetFile:
    def test_returns_file(self, client, mock_db, sample_file):
        mock_db.query.return_value.filter.return_value.first.return_value = sample_file

        response = client.get(f"/jobs/{sample_file.job_id}/files/{sample_file.id}")

        assert response.status_code == 200
        data = response.json()
        assert data["file_id"] == str(sample_file.id)
        assert data["filename"] == "verdict.txt"
        assert data["is_verdict"] is True
        assert data["verdict_label"] == "GREEK_COURT_VERDICT"

    def test_returns_404_for_unknown_file(self, client, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        response = client.get(f"/jobs/{uuid.uuid4()}/files/{uuid.uuid4()}")

        assert response.status_code == 404

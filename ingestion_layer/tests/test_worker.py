import io
import uuid
import zipfile
from unittest.mock import MagicMock, call

import pytest

from app.models import File, FileStatus, Job, JobStatus
from app.worker import finalize_job, process_file, process_job, reap_stuck_jobs


def make_zip(files: dict | None = None) -> bytes:
    if files is None:
        files = {"doc.txt": b"Hello World content here"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode()
            zf.writestr(name, content)
    return buf.getvalue()


class TestProcessJob:
    def _mock_session(self, mocker, job):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = job
        mocker.patch("app.worker.SessionLocal", return_value=session)
        return session

    def test_happy_path_stages_files_and_dispatches_chord(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = "jobs/abc/source.zip"
        session = self._mock_session(mocker, job)

        mocker.patch("app.worker.storage_service.download", return_value=make_zip())
        mocker.patch("app.worker.storage_service.upload")
        mocker.patch("app.worker.detect_mime_type", return_value="text/plain")
        mock_chord = mocker.patch("app.worker.chord")

        process_job(str(job.id))

        assert job.status == JobStatus.processing
        mock_chord.assert_called_once()
        mock_chord.return_value.apply_async.assert_called_once()
        session.commit.assert_called()

    def test_returns_early_when_job_not_found(self, mocker):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = None
        mocker.patch("app.worker.SessionLocal", return_value=session)

        process_job(str(uuid.uuid4()))

        session.commit.assert_not_called()

    def test_fails_job_when_zip_path_missing(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = None
        self._mock_session(mocker, job)

        process_job(str(job.id))

        assert job.status == JobStatus.failed
        assert job.error_message is not None

    def test_fails_job_when_download_raises(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = "jobs/abc/source.zip"
        self._mock_session(mocker, job)
        mocker.patch("app.worker.storage_service.download", side_effect=Exception("network error"))

        process_job(str(job.id))

        assert job.status == JobStatus.failed
        assert "network error" in job.error_message

    def test_fails_job_on_corrupt_zip(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = "jobs/abc/source.zip"
        self._mock_session(mocker, job)
        mocker.patch("app.worker.storage_service.download", return_value=b"this is not a zip")

        process_job(str(job.id))

        assert job.status == JobStatus.failed

    def test_expands_nested_zip_one_level(self, mocker):
        inner = make_zip({"inner.txt": b"inner content"})
        outer = make_zip({"nested.zip": inner, "top.txt": b"top content"})

        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = "jobs/abc/source.zip"
        self._mock_session(mocker, job)
        mocker.patch("app.worker.storage_service.download", return_value=outer)
        mocker.patch("app.worker.storage_service.upload")
        mocker.patch("app.worker.detect_mime_type", return_value="text/plain")
        mock_chord = mocker.patch("app.worker.chord")

        process_job(str(job.id))

        # chord should be called with 2 file tasks: inner.txt + top.txt
        chord_args = mock_chord.call_args[0][0]
        assert len(chord_args) == 2

    def test_empty_zip_fails_job(self, mocker):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w"):
            pass  # empty zip

        job = MagicMock()
        job.id = uuid.uuid4()
        job.zip_storage_path = "jobs/abc/source.zip"
        self._mock_session(mocker, job)
        mocker.patch("app.worker.storage_service.download", return_value=buf.getvalue())

        process_job(str(job.id))

        assert job.status == JobStatus.failed


class TestProcessFile:
    def _mock_session(self, mocker, file_obj):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = file_obj
        mocker.patch("app.worker.SessionLocal", return_value=session)
        return session

    def _mock_settings(self, mocker, threshold=0.5, downstream_url=None):
        mock_cfg = MagicMock()
        mock_cfg.readability_threshold = threshold
        mock_cfg.downstream_url = downstream_url
        mocker.patch("app.worker.settings", mock_cfg)
        return mock_cfg

    def test_readable_file_classified_as_verdict(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.job_id = uuid.uuid4()
        f.status = FileStatus.pending
        f.storage_path = "jobs/abc/files/doc.txt"
        f.mime_type = "text/plain"
        self._mock_session(mocker, f)
        self._mock_settings(mocker, threshold=0.5)

        mocker.patch("app.worker.storage_service.download", return_value=b"text")
        mocker.patch("app.worker.extract", return_value=("ΑΠΟΦΑΣΗ court verdict text", 0.9, None))
        mocker.patch("app.worker.classify_text", return_value={
            "is_verdict": True,
            "label": "GREEK_COURT_VERDICT",
            "confidence_reason": "Contains verdict elements",
        })

        process_file(str(f.id))

        assert f.status == FileStatus.readable
        assert f.is_verdict is True
        assert f.verdict_label == "GREEK_COURT_VERDICT"
        assert f.readability == 0.9

    def test_readable_file_not_a_verdict(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.job_id = uuid.uuid4()
        f.status = FileStatus.pending
        f.storage_path = "jobs/abc/files/doc.txt"
        f.mime_type = "text/plain"
        self._mock_session(mocker, f)
        self._mock_settings(mocker, threshold=0.5)

        mocker.patch("app.worker.storage_service.download", return_value=b"text")
        mocker.patch("app.worker.extract", return_value=("Just a regular document", 0.8, None))
        mocker.patch("app.worker.classify_text", return_value={
            "is_verdict": False,
            "label": None,
            "confidence_reason": "No verdict indicators found",
        })

        process_file(str(f.id))

        assert f.status == FileStatus.readable
        assert f.is_verdict is False
        assert f.verdict_label is None

    def test_low_readability_marks_not_readable(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.job_id = uuid.uuid4()
        f.status = FileStatus.pending
        f.storage_path = "jobs/abc/files/scan.pdf"
        f.mime_type = "application/pdf"
        self._mock_session(mocker, f)
        self._mock_settings(mocker, threshold=0.5)

        mocker.patch("app.worker.storage_service.download", return_value=b"data")
        mocker.patch("app.worker.extract", return_value=(None, 0.1, "Too few characters"))
        mock_classify = mocker.patch("app.worker.classify_text")

        process_file(str(f.id))

        assert f.status == FileStatus.not_readable
        mock_classify.assert_not_called()

    def test_skips_already_resolved_file(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.status = FileStatus.not_readable
        self._mock_session(mocker, f)

        mock_download = mocker.patch("app.worker.storage_service.download")

        process_file(str(f.id))

        mock_download.assert_not_called()

    def test_returns_early_when_file_not_found(self, mocker):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = None
        mocker.patch("app.worker.SessionLocal", return_value=session)

        process_file(str(uuid.uuid4()))
        # No exception raised

    def test_increments_completed_count_on_success(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.job_id = uuid.uuid4()
        f.status = FileStatus.pending
        f.storage_path = "jobs/abc/files/doc.txt"
        f.mime_type = "text/plain"
        session = self._mock_session(mocker, f)
        self._mock_settings(mocker, threshold=0.5)

        mocker.patch("app.worker.storage_service.download", return_value=b"text")
        mocker.patch("app.worker.extract", return_value=("Some text content", 0.9, None))
        mocker.patch("app.worker.classify_text", return_value={
            "is_verdict": False, "label": None, "confidence_reason": "not a verdict",
        })

        process_file(str(f.id))

        # Should update completed_count
        session.query.return_value.filter.return_value.update.assert_called()
        update_kwargs = session.query.return_value.filter.return_value.update.call_args[0][0]
        assert "completed_count" in update_kwargs

    def test_forwards_verdict_when_downstream_configured(self, mocker):
        f = MagicMock()
        f.id = uuid.uuid4()
        f.job_id = uuid.uuid4()
        f.status = FileStatus.pending
        f.storage_path = "jobs/abc/files/verdict.txt"
        f.mime_type = "text/plain"
        f.filename = "verdict.txt"
        self._mock_session(mocker, f)
        self._mock_settings(mocker, threshold=0.5, downstream_url="http://downstream/ingest")

        mocker.patch("app.worker.storage_service.download", return_value=b"text")
        mocker.patch("app.worker.extract", return_value=("ΑΠΟΦΑΣΗ court text", 0.9, None))
        mocker.patch("app.worker.classify_text", return_value={
            "is_verdict": True, "label": "GREEK_COURT_VERDICT", "confidence_reason": "verdict",
        })
        mock_forward = mocker.patch("app.worker._forward_verdict")

        process_file(str(f.id))

        mock_forward.assert_called_once_with(
            "ΑΠΟΦΑΣΗ court text", f.filename, "http://downstream/ingest"
        )


class TestFinalizeJob:
    def _setup(self, mocker, job, completed: int, failed: int):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = job
        session.query.return_value.filter.return_value.scalar.side_effect = [completed, failed]
        mocker.patch("app.worker.SessionLocal", return_value=session)
        return session

    def test_marks_done_when_no_failures(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        self._setup(mocker, job, completed=5, failed=0)

        finalize_job([], str(job.id))

        assert job.status == JobStatus.done
        assert job.completed_count == 5
        assert job.failed_count == 0

    def test_marks_partial_when_some_fail(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        self._setup(mocker, job, completed=3, failed=2)

        finalize_job([], str(job.id))

        assert job.status == JobStatus.partial

    def test_marks_failed_when_all_fail(self, mocker):
        job = MagicMock()
        job.id = uuid.uuid4()
        self._setup(mocker, job, completed=0, failed=5)

        finalize_job([], str(job.id))

        assert job.status == JobStatus.failed

    def test_returns_early_when_job_not_found(self, mocker):
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = None
        mocker.patch("app.worker.SessionLocal", return_value=session)

        finalize_job([], str(uuid.uuid4()))
        # No exception raised


class TestReapStuckJobs:
    def test_marks_stuck_processing_jobs_as_failed(self, mocker):
        stuck_job = MagicMock()
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = [stuck_job]
        mocker.patch("app.worker.SessionLocal", return_value=session)

        reap_stuck_jobs()

        assert stuck_job.status == JobStatus.failed
        assert "timed out" in stuck_job.error_message
        session.commit.assert_called_once()

    def test_does_nothing_when_no_stuck_jobs(self, mocker):
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = []
        mocker.patch("app.worker.SessionLocal", return_value=session)

        reap_stuck_jobs()

        session.commit.assert_called_once()

    def test_reaps_multiple_stuck_jobs(self, mocker):
        stuck_jobs = [MagicMock(), MagicMock(), MagicMock()]
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = stuck_jobs
        mocker.patch("app.worker.SessionLocal", return_value=session)

        reap_stuck_jobs()

        for job in stuck_jobs:
            assert job.status == JobStatus.failed

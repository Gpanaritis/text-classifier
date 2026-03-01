# File Split API - MVP PRD

## Overview

A REST API service that accepts a ZIP archive, asynchronously processes each contained file, classifies whether text can be reliably extracted from it, and stores both the raw file and the extracted text in persistent storage. The primary consumers are backend services or developers who need bulk document ingestion with per-file readability classification.

## Roles

| Role | Description | Key Permissions |
|------|-------------|-----------------|
| API Consumer | A developer or backend service calling the API | Submit ZIP jobs, poll job/file status, read extracted results |

---

## User Scenarios

### 1. Submit a ZIP for Processing

**Role:** API Consumer
**Goal:** Upload a ZIP file and kick off async text extraction

**Flow:**
1. Consumer sends `POST /jobs` with a ZIP file as `multipart/form-data`
2. API validates the upload is a ZIP (rejects otherwise with `400`)
3. API stores the raw ZIP in MinIO and creates a `Job` record in Postgres with status `queued`
4. API returns `201` with `{ job_id, status: "queued", created_at }`
5. Celery worker picks up the job, unpacks the ZIP, creates a `File` record per entry with status `pending`, and begins processing each file
6. Job status transitions: `queued → processing → done | partial | failed`

**Edge Cases:**
- Invalid ZIP (corrupt, password-protected): job immediately set to `failed` with error message
- Empty ZIP (no files inside): job set to `failed` with reason `"no files found"`
- ZIP contains nested ZIPs: treat inner ZIPs as opaque files — classify as `not_readable`, do not recurse
- File within ZIP is 0 bytes: mark as `not_readable` with reason `"empty file"`
- Unsupported file type (e.g. `.exe`, `.bin`): mark as `not_readable` with reason `"unsupported format"`

**Acceptance Criteria:**
- [ ] `POST /jobs` accepts `multipart/form-data` with a `file` field
- [ ] Returns `job_id` immediately (does not wait for processing)
- [ ] Raw ZIP stored in MinIO; path recorded in `jobs` table
- [ ] One `File` record created per file entry in the ZIP
- [ ] Job status is `queued` on creation, transitions correctly through processing

---

### 2. Poll Job Status

**Role:** API Consumer
**Goal:** Check whether a job has finished and how many files succeeded

**Flow:**
1. Consumer sends `GET /jobs/{job_id}`
2. API returns job-level summary:
   ```json
   {
     "job_id": "uuid",
     "status": "processing",
     "file_count": 120,
     "completed_count": 45,
     "failed_count": 2,
     "created_at": "...",
     "updated_at": "..."
   }
   ```
3. Consumer polls until `status` is one of: `done`, `partial`, `failed`

**Job Terminal States:**
| Status | Meaning |
|--------|---------|
| `done` | All files processed successfully |
| `partial` | At least one file succeeded, at least one failed |
| `failed` | All files failed, or ZIP could not be unpacked |

**Edge Cases:**
- Unknown `job_id`: return `404`

**Acceptance Criteria:**
- [ ] Returns correct counts as files are processed
- [ ] `status` reflects correct terminal state on completion
- [ ] `404` for non-existent job ID

---

### 3. Retrieve Per-File Results

**Role:** API Consumer
**Goal:** Get the classification and extracted text for every file in a job

**Flow:**
1. Consumer sends `GET /jobs/{job_id}/files`
2. API returns a paginated list of file records:
   ```json
   {
     "job_id": "uuid",
     "page": 1,
     "page_size": 50,
     "total": 120,
     "files": [
       {
         "file_id": "uuid",
         "filename": "document.pdf",
         "mime_type": "application/pdf",
         "status": "readable",
         "confidence": 0.97,
         "extracted_text": "...",
         "error_reason": null,
         "created_at": "..."
       }
     ]
   }
   ```
3. Consumer can also fetch a single file: `GET /jobs/{job_id}/files/{file_id}`

**File Statuses:**
| Status | Meaning |
|--------|---------|
| `pending` | Not yet processed |
| `processing` | Currently being processed |
| `readable` | Text successfully extracted |
| `not_readable` | Could not extract text reliably |
| `failed` | Processing error (see `error_reason`) |

**Edge Cases:**
- Job still in progress: returns files processed so far (partial list)
- `extracted_text` is `null` for `not_readable` and `failed` files
- Large extracted text: no truncation in API response; consumer handles pagination of files

**Acceptance Criteria:**
- [ ] `GET /jobs/{job_id}/files` returns paginated results
- [ ] `GET /jobs/{job_id}/files/{file_id}` returns single file detail
- [ ] `extracted_text` populated only for `readable` files
- [ ] `confidence` and `error_reason` fields present on all file records
- [ ] `404` for unknown job or file ID

---

## Data Model

### `jobs`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `status` | enum | `queued`, `processing`, `done`, `partial`, `failed` |
| `file_count` | int | Total files found in ZIP |
| `completed_count` | int | Files successfully classified |
| `failed_count` | int | Files that errored |
| `zip_storage_path` | text | MinIO object path |
| `error_message` | text | Populated if ZIP itself fails |
| `created_at` | timestamp | |
| `updated_at` | timestamp | |

### `files`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `job_id` | UUID FK → jobs | |
| `filename` | text | Original filename from ZIP |
| `mime_type` | text | Detected MIME type |
| `storage_path` | text | MinIO object path for raw file |
| `status` | enum | `pending`, `processing`, `readable`, `not_readable`, `failed` |
| `readability` | enum | `readable`, `not_readable`, `unknown` |
| `confidence` | float | Extraction confidence score (0.0–1.0) |
| `extracted_text` | text | Null if not readable |
| `error_reason` | text | Human-readable failure reason |
| `created_at` | timestamp | |
| `updated_at` | timestamp | |

---

## Scope

### In Scope (MVP)
- `POST /jobs` — upload ZIP, create async job
- `GET /jobs/{id}` — poll job-level status and counts
- `GET /jobs/{id}/files` — paginated per-file results
- `GET /jobs/{id}/files/{file_id}` — single file detail
- PDF text extraction (layout-preserving, plain text with spacing)
- Image OCR via pytesseract (layout-preserving)
- Best-effort extraction for DOCX, XLSX, TXT, HTML
- Readability classification with confidence score
- Greek court verdict classification via Claude AI (runs automatically for every readable file as part of job processing)
- Raw file storage in MinIO
- Extracted text + metadata stored in Postgres
- Partial success — job completes even if some files fail
- All services run via Docker Compose

### Out of Scope (Future)
- **API authentication** — no auth for MVP; add API keys or JWT in v2
- **Webhooks** — polling only for MVP; add webhook callbacks in v2
- **Retry logic** — failed files are not retried; deferred to v2
- **Nested ZIP recursion** — inner ZIPs treated as opaque files
- **File deduplication** — same file uploaded twice creates two records
- **Streaming uploads** — full ZIP must be uploaded before processing begins
- **Admin/management UI** — API-only for MVP

---

## Technical Context

### Tech Stack

| Layer | Choice | Notes |
|-------|--------|-------|
| **API Framework** | FastAPI | Existing codebase; async-native |
| **Task Queue** | Celery | Async job processing |
| **Message Broker** | Redis | Celery broker + result backend |
| **Database** | PostgreSQL | Existing; relational, handles jobs→files well |
| **ORM / Migrations** | SQLAlchemy + Alembic | Existing |
| **Object Storage** | MinIO | Self-hosted S3-compatible; single Docker service |
| **PDF Extraction** | pdfplumber | Layout-preserving text extraction |
| **OCR** | pytesseract + Pillow | Image text extraction |
| **DOCX** | python-docx | Best-effort Word document extraction |
| **XLSX** | openpyxl | Best-effort spreadsheet extraction |
| **HTML** | BeautifulSoup4 | Best-effort HTML text extraction |
| **MIME Detection** | python-magic | Reliable file type detection by content |
| **Deployment** | Docker Compose | API + Worker + Redis + Postgres + MinIO |

### Services (Docker Compose)

| Service | Image | Purpose |
|---------|-------|---------|
| `api` | custom | FastAPI application |
| `worker` | custom (same image) | Celery worker |
| `redis` | `redis:alpine` | Broker + result backend |
| `db` | `postgres:16` | Primary database |
| `minio` | `minio/minio` | Object storage |

### Integrations

| Service | Purpose | Data Flow |
|---------|---------|-----------|
| MinIO | Store raw ZIP and extracted files | API writes on upload; worker writes per-file; paths stored in DB |
| Redis | Celery message broker | API enqueues job; worker dequeues and processes |

### Constraints
- Must run entirely via `docker compose up` with no external dependencies
- No authentication required for MVP
- Python 3.11+

---

## Open Questions
- Should `extracted_text` be stored in the DB directly, or written to MinIO with only a path stored in the DB? (Large PDFs could produce very large text blobs — worth considering for files > ~1MB of text.)
- What confidence threshold distinguishes `readable` from `not_readable`? (Suggested default: 0.5, configurable via env var.)
- Should the API support uploading individual files directly (not inside a ZIP) in v2, or always ZIP-only?

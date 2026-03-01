from fastapi import HTTPException, status


class JobNotFound(HTTPException):
    def __init__(self, job_id: str):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job {job_id} not found",
        )


class FileNotFound(HTTPException):
    def __init__(self, file_id: str):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"File {file_id} not found",
        )


class InvalidZip(HTTPException):
    def __init__(self, detail: str = "Uploaded file is not a valid ZIP"):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        )

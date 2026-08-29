from typing import Any, Dict, Optional
from pydantic import BaseModel, Field


class ProblemDetail(BaseModel):
    type: str = Field(default="about:blank", description="URI reference identifying the problem type")
    title: str = Field(..., description="Short, human-readable summary of the problem")
    status: int = Field(..., description="HTTP status code")
    detail: Optional[str] = Field(None, description="Human-readable explanation specific to this occurrence")
    instance: Optional[str] = Field(None, description="URI reference identifying specific occurrence")
    invalid_params: Optional[list[Dict[str, Any]]] = Field(None, description="Validation errors if applicable")


class DomainError(Exception):
    def __init__(self, message: str, status_code: int = 400, error_type: str = "https://errors.aiops.dev/domain-error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type


class NotFoundError(DomainError):
    def __init__(self, message: str = "Resource not found"):
        super().__init__(message, status_code=404, error_type="https://errors.aiops.dev/not-found")


class ConflictError(DomainError):
    def __init__(self, message: str = "Resource conflict"):
        super().__init__(message, status_code=409, error_type="https://errors.aiops.dev/conflict")


class AuthenticationError(DomainError):
    def __init__(self, message: str = "Authentication failed"):
        super().__init__(message, status_code=401, error_type="https://errors.aiops.dev/unauthorized")

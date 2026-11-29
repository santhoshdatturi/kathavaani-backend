from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    AUTHENTICATION_REQUIRED = "authentication_required"
    INVALID_AUTHENTICATION_TOKEN = "invalid_authentication_token"
    AUTHENTICATION_SERVICE_UNAVAILABLE = "authentication_service_unavailable"
    FORBIDDEN = "forbidden"
    VALIDATION_FAILED = "validation_failed"
    INVALID_REQUEST = "invalid_request"
    CONFLICT = "conflict"
    NOT_FOUND = "not_found"
    USER_NOT_FOUND = "user_not_found"
    CUSTOMER_NOT_FOUND = "customer_not_found"
    SUPPLIER_NOT_FOUND = "supplier_not_found"
    FILE_NOT_FOUND = "file_not_found"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"
    EXTERNAL_SERVICE_FAILED = "external_service_failed"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    STORAGE_OPERATION_FAILED = "storage_operation_failed"
    INTERNAL_OPERATION_FAILED = "internal_operation_failed"
    FILENAME_REQUIRED = "filename_required"
    INVALID_FILE_STATE = "invalid_file_state"


class AppError(Exception):
    """Base application error with a safe public message and private context."""

    code: ErrorCode
    safe_message: str
    context: dict[str, Any]

    def __init__(
        self,
        safe_message: str,
        *,
        code: ErrorCode,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message
        self.code = code
        self.context = context or {}


class AuthenticationError(AppError):
    pass


class AuthenticationRequired(AuthenticationError):
    def __init__(self) -> None:
        super().__init__(
            "Authentication is required.",
            code=ErrorCode.AUTHENTICATION_REQUIRED,
        )


class InvalidAuthenticationToken(AuthenticationError):
    def __init__(self, message: str = "Invalid authentication token.") -> None:
        super().__init__(
            message,
            code=ErrorCode.INVALID_AUTHENTICATION_TOKEN,
        )


class AuthenticationServiceUnavailable(AppError):
    def __init__(self) -> None:
        super().__init__(
            "Authentication service unavailable.",
            code=ErrorCode.AUTHENTICATION_SERVICE_UNAVAILABLE,
        )


class Forbidden(AppError):
    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
        *,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=ErrorCode.FORBIDDEN, context=context)


class ValidationFailed(AppError):
    def __init__(
        self,
        message: str = "Request validation failed.",
        *,
        code: ErrorCode = ErrorCode.VALIDATION_FAILED,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class ConflictError(AppError):
    def __init__(
        self,
        message: str = "Request conflicts with the current resource state.",
        *,
        code: ErrorCode = ErrorCode.CONFLICT,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class NotFoundError(AppError):
    def __init__(
        self,
        message: str = "Resource not found.",
        *,
        code: ErrorCode = ErrorCode.NOT_FOUND,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class DependencyUnavailable(AppError):
    def __init__(
        self,
        message: str = "A required dependency is unavailable.",
        *,
        code: ErrorCode = ErrorCode.DEPENDENCY_UNAVAILABLE,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class ExternalServiceFailed(AppError):
    def __init__(
        self,
        message: str = "External service request failed.",
        *,
        code: ErrorCode = ErrorCode.EXTERNAL_SERVICE_FAILED,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class InternalOperationFailed(AppError):
    def __init__(
        self,
        message: str = "Internal operation failed.",
        *,
        code: ErrorCode = ErrorCode.INTERNAL_OPERATION_FAILED,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class FileNotFound(NotFoundError):
    def __init__(self, file_id: str) -> None:
        super().__init__(
            "File not found.",
            code=ErrorCode.FILE_NOT_FOUND,
            context={"file_id": file_id},
        )


class CustomerNotFound(NotFoundError):
    def __init__(self, customer_id: str) -> None:
        super().__init__(
            "Customer not found.",
            code=ErrorCode.CUSTOMER_NOT_FOUND,
            context={"customer_id": customer_id},
        )


class SupplierNotFound(NotFoundError):
    def __init__(self, supplier_id: str) -> None:
        super().__init__(
            "Supplier not found.",
            code=ErrorCode.SUPPLIER_NOT_FOUND,
            context={"supplier_id": supplier_id},
        )

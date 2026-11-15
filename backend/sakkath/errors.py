"""SAKKATH exception hierarchy.

Every error carries a stable machine-readable ``code`` so the WebSocket protocol
can surface failures without leaking stack traces to the frontend.
"""

from __future__ import annotations

from typing import Any


class SakkathError(Exception):
    """Base class for all SAKKATH errors."""

    code = "sakkath_error"

    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


class ConfigError(SakkathError):
    code = "config_error"


class NotConfiguredError(SakkathError):
    """Raised when a feature needs configuration/credentials that are absent.

    This is deliberately *not* faked: callers receive a clear, actionable message
    instead of a pretend-success result.
    """

    code = "not_configured"


class ProtocolError(SakkathError):
    code = "protocol_error"


class AuthenticationError(SakkathError):
    code = "auth_error"


class MemoryError_(SakkathError):
    code = "memory_error"

    # trailing underscore: avoid shadowing builtins.MemoryError
    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__(message, detail=detail)


class LLMError(SakkathError):
    code = "llm_error"


class LLMUnavailableError(LLMError):
    code = "llm_unavailable"


class VoiceError(SakkathError):
    code = "voice_error"


class VisionError(SakkathError):
    code = "vision_error"


# --------------------------------------------------------------------------- #
# Tool errors
# --------------------------------------------------------------------------- #
class ToolError(SakkathError):
    code = "tool_error"


class ToolNotFoundError(ToolError):
    code = "tool_not_found"


class ToolValidationError(ToolError):
    code = "tool_invalid_arguments"


class PermissionDeniedError(ToolError):
    code = "tool_permission_denied"


class ConfirmationRequiredError(ToolError):
    code = "tool_confirmation_required"


class ConfirmationDeniedError(ToolError):
    code = "tool_confirmation_denied"


class ToolTimeoutError(ToolError):
    code = "tool_timeout"


class ToolExecutionError(ToolError):
    code = "tool_execution_failed"

"""Content-free error contracts shared by text provider adapters."""

from pydantic import ValidationError


class ProviderError(RuntimeError):
    """Safe-to-display provider failure; credentials and response bodies are omitted."""

    failure_class = "provider"

    def __init__(self, message: str, *, failure_class: str | None = None):
        self.failure_class = failure_class or type(self).failure_class
        super().__init__(message)


class ProviderCapabilityError(ProviderError):
    """Request requires a capability the selected adapter does not provide."""

    failure_class = "capability"


class StructuredOutputError(ProviderError):
    """Recoverable structured response failure with value-free corrective context."""

    def __init__(self, safe_reason: str):
        self.safe_reason = safe_reason
        super().__init__(
            "The provider returned an invalid structured response.",
            failure_class="contract",
        )


def failure_class_for(exc: Exception) -> str:
    name = type(exc).__name__.casefold()
    if "timeout" in name:
        return "timeout"
    status = getattr(exc, "status_code", None)
    if status == 429:
        return "rate_limit"
    if isinstance(status, int) and status >= 500:
        return "server"
    if isinstance(status, int) and status >= 400:
        return "request_rejected"
    if any(token in name for token in ("connection", "network", "transport")):
        return "transport"
    return "provider"


def validation_summary(error: ValidationError) -> str:
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ())) or "response"
        details.append(f"{location}:{item.get('type', 'invalid')}")
    return "; ".join(details[:8]) or "schema validation failed"

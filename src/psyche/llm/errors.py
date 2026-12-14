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

    def __init__(self, safe_reason: str, *, failure_class: str = "contract"):
        self.safe_reason = safe_reason
        super().__init__(
            "The provider returned an invalid structured response.",
            failure_class=failure_class,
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
    if isinstance(exc, ValidationError):
        if any(item.get("type") == "json_invalid" for item in exc.errors()):
            return "malformed_response"
        return "schema_validation"
    declared = getattr(exc, "failure_class", None)
    if declared in {
        "provider", "capability", "contract", "malformed_response", "schema_validation",
        "rate_limit", "server", "request_rejected", "timeout", "transport",
    }:
        return declared
    if any(token in name for token in ("jsondecode", "malformed", "responsevalidation")):
        return "malformed_response"
    if any(token in name for token in ("connection", "network", "transport")):
        return "transport"
    if isinstance(exc, ValueError):
        return "malformed_response"
    return "unknown"


def validation_summary(error: ValidationError) -> str:
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ())) or "response"
        details.append(f"{location}:{item.get('type', 'invalid')}")
    return "; ".join(details[:8]) or "schema validation failed"

# Browser adapters expose a small optional stage/class contract; old versions
# may only report a generic exception. Never derive causes from message text.
BROWSER_FAILURE_STAGES = frozenset({"session", "fresh_chat", "generation", "deletion", "completion", "unknown"})
BROWSER_FAILURE_CLASSES = frozenset({
    "provider", "capability", "contract", "malformed_response", "schema_validation",
    "rate_limit", "server", "request_rejected", "timeout", "transport", "unknown",
})


def browser_failure_evidence(exc: Exception) -> dict[str, str]:
    stage = getattr(exc, "stage", None)
    if not isinstance(stage, str) or stage not in BROWSER_FAILURE_STAGES:
        stage = "unknown"
    # The exception classifier does not inspect exception messages. Do not
    # retain schema errors, stack traces or arbitrary provider attributes.
    try:
        category = failure_class_for(exc)
    except Exception:
        category = "unknown"
    if not isinstance(category, str) or category not in BROWSER_FAILURE_CLASSES:
        category = "unknown"
    return {"failure_stage": stage, "failure_class": category}


def valid_browser_failure_evidence(attempt: dict) -> bool:
    fields = {"failure_stage", "failure_class"}
    present = fields & set(attempt)
    if not present:
        return True  # historical evidence has no failure classification
    return (present == fields and attempt.get("status") == "failed"
            and isinstance(attempt["failure_stage"], str)
            and attempt["failure_stage"] in BROWSER_FAILURE_STAGES
            and isinstance(attempt["failure_class"], str)
            and attempt["failure_class"] in BROWSER_FAILURE_CLASSES)

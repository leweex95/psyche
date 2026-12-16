"""Explicit restricted synthetic acceptance mode; never enables release."""
import os

from psyche.llm.errors import ProviderError


def restricted():
    # Invalid nonempty policy settings fail closed rather than enable live work.
    return os.environ.get("PSYCHE_RESTRICTED_BETA", "") != ""


def deny_external():
    if restricted():
        raise ProviderError("Restricted synthetic acceptance prohibits external model dispatch.")

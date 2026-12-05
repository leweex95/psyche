"""Configuration and initialization commands."""
import json

import typer

from ..config import load_config, save_llm_settings
from ..storage.encryption import EncryptionError
from .runtime import console, services

config_app = typer.Typer(help="View and update configuration")

def init():
    """Initialize encrypted local storage."""
    try:
        _, db = services()
        db.close()
    except (EncryptionError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    console.print("Encrypted local storage initialized.")
    console.print("Cloud conversations send bounded conversation context to the configured LLM provider.")


@config_app.command("show")
def config_show():
    """Display effective configuration without credentials."""
    config = load_config()
    console.print_json(json.dumps(config.model_dump(mode="json"), indent=2))


@config_app.command("set")
def config_set(
    provider: str | None = typer.Option(None, "--provider", help="LLM provider name."),
    model: str | None = typer.Option(None, "--model", help="Backend model identifier."),
):
    """Set the provider and/or backend model in config/local.yaml."""
    if provider is None and model is None:
        raise typer.BadParameter("Provide --provider, --model, or both.")
    try:
        save_llm_settings(provider=provider, model=model)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter("Could not save the LLM settings.") from exc
    console.print("LLM settings saved to config/local.yaml.")

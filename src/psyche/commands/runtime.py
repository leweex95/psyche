"""Shared service construction for CLI command groups."""

import asyncio

import typer
from dotenv import load_dotenv
from rich.console import Console

from ..config import load_config
from ..storage.database import Database

console = Console()


def services():
    load_dotenv()
    config = load_config()
    db = Database(config.data_dir)
    return config, db


def _close_provider_clients_sync(provider) -> None:
    close = getattr(provider, "aclose", None)
    if close is not None:
        asyncio.run(close())


def _require_cloud_processing(config, db=None) -> None:
    if not getattr(getattr(config, "privacy", None), "cloud_processing_allowed", True):
        if db is not None:
            db.close()
        raise typer.BadParameter(
            "Cloud processing is disabled in configuration; the selected text LLM is not local."
        )

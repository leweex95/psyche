"""Shared service construction for CLI command groups."""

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

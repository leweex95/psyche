"""Psyche command registration and executable entry point."""
import typer

from .commands.voice import audio_app, voice_app
from .commands.configuration import config_app, init
from .commands.doctor import doctor
from .commands.imports import import_file, import_audio
from .commands.data import export, delete_local_data
from .commands.sessions import session_app, sessions_app
from .commands.memory import memory_app

app = typer.Typer(help="Local-first psychological support companion", no_args_is_help=True)
app.add_typer(session_app, name="session")
app.add_typer(sessions_app, name="sessions")
app.add_typer(config_app, name="config")
app.add_typer(memory_app, name="memory")
app.add_typer(audio_app, name="audio")
app.add_typer(voice_app, name="voice")
app.command()(init)
app.command()(doctor)
app.command("import")(import_file)
app.command("import-audio")(import_audio)
app.command()(export)
app.command("delete-local-data")(delete_local_data)


@app.command()
def web(port: int = typer.Option(8765, "--port", min=1024, max=65535)):
    """Open the private loopback-only browser workspace."""
    from .web import serve

    serve(port)

@app.command("bridge")
def bridge(configure: bool = typer.Option(False, "--configure", help="Replace encrypted bridge configuration."),
           no_browser: bool = typer.Option(False, "--no-browser", help="Do not open the private website."),
           enable_workspace: bool = typer.Option(False, "--enable-workspace", help="Explicitly enable paired remote data access."),
           show_pairing: bool = typer.Option(False, "--show-pairing", help="Display the local workspace pairing key."),
           disable_workspace: bool = typer.Option(False, "--disable-workspace", help="Disable remote data access.")):
    """Run the outbound-only synthetic private website connection."""
    from .cloud_bridge import BridgeError, start_bridge

    try:
        start_bridge(configure, open_browser=not no_browser, enable_workspace=enable_workspace,
                     show_pairing=show_pairing, disable_workspace=disable_workspace)
    except BridgeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


if __name__ == "__main__":
    app()

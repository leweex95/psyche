"""Memory-context (active context) CLI commands.

Extracted from ``psyche.cli`` so agents can navigate and edit this command
group without reading the whole CLI module.
"""
import typer

from psyche import cli as _cli


def _services():
    return _cli.services()


def _console():
    return _cli.console


memory_context_app = typer.Typer(help="Manage explicitly user-curated cross-session context")


@memory_context_app.command("add")
def memory_context_add(
    category: str,
    content: str = typer.Argument(...),
    session_id: str | None = typer.Option(None, "--session-id"),
    message_id: str | None = typer.Option(None, "--message-id"),
):
    """Explicitly add a user-curated ongoing concern, goal, exercise, question, or preference."""
    if bool(session_id) != bool(message_id):
        raise typer.BadParameter("Specify both --session-id and --message-id, or neither.")
    _, db = _services()
    try:
        if message_id:
            if not db.session_exists(session_id) or not any(
                row[0] == message_id for row in db.get_user_messages(session_id)
            ):
                raise typer.BadParameter("The message must be a user message in the specified session.")
        context_id = db.create_active_context(category, content, message_id)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    finally:
        db.close()
    _console().print(f"Active context saved as {context_id}. It will be included only within its configured budget.")


@memory_context_app.command("list")
def memory_context_list(all_statuses: bool = typer.Option(False, "--all")):
    """List active context, or include completed and dismissed history with --all."""
    _, db = _services()
    try:
        for item in db.list_active_context(include_inactive=all_statuses):
            sources = ", ".join(
                f"{source['source_type']}:{source['source_id']}" for source in item["sources"]
            )
            _console().print(
                f"{item['id']} · {item['category']} [{item['status']}; "
                f"last confirmed {item['last_confirmed_at']}; source {sources}]\n  {item['content']}"
            )
    finally:
        db.close()


@memory_context_app.command("update")
def memory_context_update(
    context_id: str,
    content: str = typer.Argument(...),
    message_id: str | None = typer.Option(None, "--message-id"),
):
    """Correct and reconfirm an active-context item; updates are auditable."""
    _, db = _services()
    try:
        if message_id and not any(row[0] == message_id for session in db.list_sessions()
                                  for row in db.get_user_messages(session[0])):
            raise typer.BadParameter("The source message must be an existing user message.")
        updated = db.update_active_context(context_id, content, message_id)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    finally:
        db.close()
    if not updated:
        raise typer.BadParameter("Active-context item not found.")
    _console().print(f"Active context {context_id} corrected and reconfirmed.")


@memory_context_app.command("complete")
def memory_context_complete(context_id: str):
    """Mark an active concern, goal, exercise, or question as completed."""
    _set_memory_context_status(context_id, "completed")


@memory_context_app.command("dismiss")
def memory_context_dismiss(context_id: str):
    """Dismiss an active-context item without deleting its review history."""
    _set_memory_context_status(context_id, "dismissed")


def _set_memory_context_status(context_id: str, status: str) -> None:
    _, db = _services()
    try:
        updated = db.set_active_context_status(context_id, status)
    finally:
        db.close()
    if not updated:
        raise typer.BadParameter("Active-context item not found.")
    _console().print(f"Active context {context_id} marked {status}.")


@memory_context_app.command("delete")
def memory_context_delete(context_id: str):
    """Permanently remove an active-context item and its local audit history."""
    _, db = _services()
    try:
        deleted = db.delete_active_context(context_id)
    finally:
        db.close()
    if not deleted:
        raise typer.BadParameter("Active-context item not found.")
    _console().print(f"Active context {context_id} and its local history deleted.")

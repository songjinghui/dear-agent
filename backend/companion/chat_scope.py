"""One privacy boundary shared by preview, context building and provider reuse."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

def material_only(session_id: str, content: str, scope: str) -> bool:
    # Old API clients may still explicitly request isolation. Auto no longer
    # treats the existence of a link/card as permission to discard dialogue.
    return scope == "material"


def scoped_settings(settings: dict, isolated: bool) -> dict:
    if not isolated:
        return settings
    # Do not change stored switches. A later explicit personal turn still follows
    # the user's normal settings and exact per-memory approval requirements.
    return {**settings, "isolated_material_context": True,
            "use_memories_in_cloud": False, "use_archive_history": False,
            "agent_definition": "", "chat_mode_prompt": None, "manager_mode_prompt": None}


@contextmanager
def scoped_cli_context(context, isolated: bool, permission_revision: str = ""):
    if not isolated:
        if permission_revision:
            # A revoked grant cannot resume a provider thread carrying the old
            # injected memories. Keep old state durable, under its old scope.
            prefix = f"permissions:{permission_revision}:"
            directory = Path(context.data_dir) / "permission-scopes" / sha256(permission_revision.encode()).hexdigest()[:16]
            yield replace(context, get_state=lambda key: context.get_state(prefix + key),
                          set_state=lambda key, value: context.set_state(prefix + key, value), data_dir=str(directory))
        else:
            yield context
        return
    state = {}
    # Fresh plugin identity, state and working directory: no personal thread
    # resume, no overwrite of its continuation, no reuse of its local artifacts.
    with TemporaryDirectory(prefix="material-cli-") as directory:
        yield replace(context, session_id=str(uuid4()), data_dir=directory,
                      get_state=state.get, set_state=state.__setitem__)

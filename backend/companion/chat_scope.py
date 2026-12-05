"""Keep CLI provider threads from resuming context a revoked memory grant allowed."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path


@contextmanager
def scoped_cli_context(context, permission_revision: str = ""):
    if not permission_revision:
        yield context
        return
    # A revoked grant cannot resume a provider thread carrying the old
    # injected memories. Keep old state durable, under its old scope.
    prefix = f"permissions:{permission_revision}:"
    directory = Path(context.data_dir) / "permission-scopes" / sha256(permission_revision.encode()).hexdigest()[:16]
    yield replace(context, get_state=lambda key: context.get_state(prefix + key),
                  set_state=lambda key, value: context.set_state(prefix + key, value), data_dir=str(directory))

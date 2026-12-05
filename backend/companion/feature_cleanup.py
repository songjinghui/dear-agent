"""Discard local data left behind by the retired external material feature."""

import hashlib

import keyring
from keyring.errors import PasswordDeleteError

from .common import KEYRING_SERVICE


def discard_external_materials(db) -> None:
    endpoint = db.execute("SELECT value FROM settings WHERE key='transcription_endpoint'").fetchone()
    if endpoint:
        account = "material-transcription:" + hashlib.sha256(endpoint["value"].encode()).hexdigest()
        try:
            keyring.delete_password(KEYRING_SERVICE, account)
        except PasswordDeleteError:
            pass
        except Exception:
            # Keep the endpoint so the stored key can be removed on a later start.
            return
    db.execute("DROP TABLE IF EXISTS external_materials")
    db.execute("DELETE FROM settings WHERE key IN ('transcription_endpoint', 'transcription_model')")

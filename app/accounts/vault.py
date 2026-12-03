"""Server-side resolution of vault references (connector and webhook secrets).

Only references are stored in the database and exported Bibles carry the text
"Stored in vault". Values are resolved here, at execution time, and must never
be logged or written to run records.

Resolution order:
1. settings.AGENT_VAULT_RESOLVER: dotted path to a callable(ref) -> str, for a
   real vault.
2. Built-in "env://NAME" (or "env:NAME") references, read from the process
   environment. Handy for local development.
Anything else raises VaultError.
"""

import os

from django.conf import settings
from django.utils.module_loading import import_string


class VaultError(Exception):
    """The reference could not be resolved. The message never contains a secret."""


def resolve(ref):
    if not ref:
        raise VaultError("No credential reference is configured.")
    resolver_path = getattr(settings, "AGENT_VAULT_RESOLVER", "") or os.environ.get("AGENT_VAULT_RESOLVER", "")
    if resolver_path:
        try:
            value = import_string(resolver_path)(ref)
        except VaultError:
            raise
        except Exception as exc:  # never echo the resolver's message: it may hold data
            raise VaultError(f"The vault resolver failed ({type(exc).__name__}).") from None
        if not value:
            raise VaultError("The vault returned no value for this reference.")
        return value
    for prefix in ("env://", "env:"):
        if ref.startswith(prefix):
            value = os.environ.get(ref[len(prefix):], "")
            if not value:
                raise VaultError("The referenced environment variable is not set.")
            return value
    raise VaultError("No vault resolver is configured for this reference scheme.")

"""Bot authentication: Authorization: Bearer <token_id>.<secret>.

Django resolves the token ID, checks expiry and revocation, and verifies the
secret with its password hasher. Only the hash is stored.
"""

import secrets

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from .models import AgentApiCredential

TOKEN_PREFIX = "tda_"
_DUMMY_HASH = None


class AgentAuthError(Exception):
    pass


def issue_credential(agent, label, expires_at=None):
    """Create a credential and return (credential, token). The token is shown once."""
    token_id = TOKEN_PREFIX + secrets.token_hex(8)
    while AgentApiCredential.objects.filter(token_id=token_id).exists():
        token_id = TOKEN_PREFIX + secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    credential = AgentApiCredential.objects.create(
        agent=agent,
        label=label,
        token_id=token_id,
        secret_hash=make_password(secret),
        expires_at=expires_at,
    )
    return credential, f"{token_id}.{secret}"


def revoke_credential(credential):
    if credential.revoked_at is None:
        credential.revoked_at = timezone.now()
        credential.save(update_fields=["revoked_at"])
    return credential


def _dummy_check(secret):
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = make_password(secrets.token_urlsafe(16))
    check_password(secret, _DUMMY_HASH)


def authenticate_agent(request):
    """Return the authenticated Agent or raise AgentAuthError. Never logs the header."""
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise AgentAuthError("Missing bearer token.")
    token_id, sep, secret = value.strip().partition(".")
    if not sep or not token_id or not secret:
        raise AgentAuthError("Malformed bearer token.")
    credential = (
        AgentApiCredential.objects.select_related("agent", "agent__user").filter(token_id=token_id).first()
    )
    if credential is None:
        _dummy_check(secret)
        raise AgentAuthError("Invalid token.")
    now = timezone.now()
    if credential.revoked_at is not None:
        raise AgentAuthError("Token revoked.")
    if credential.expires_at is not None and credential.expires_at <= now:
        raise AgentAuthError("Token expired.")

    def _upgrade(raw):
        credential.secret_hash = make_password(raw)
        credential.save(update_fields=["secret_hash"])

    if not check_password(secret, credential.secret_hash, setter=_upgrade):
        raise AgentAuthError("Invalid token.")
    user = credential.agent.user
    if user is not None and not user.is_active:
        raise AgentAuthError("Agent account is inactive.")
    return credential.agent

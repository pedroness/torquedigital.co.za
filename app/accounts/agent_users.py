"""Each agent has its own Django user account in the "agent" group.

The account is created when the agent is added (console site, Django admin,
or anywhere Agent.save() runs without a user). It gets an unusable password:
agents authenticate to the API with AgentApiCredential bearer tokens, not by
logging in. The username is derived from the agent name and is never "admin".
"""

from django.contrib.auth import get_user_model
from django.utils.text import slugify

from .permissions import set_agent_role

RESERVED_USERNAMES = {"admin"}


def agent_username_base(name):
    base = slugify(name or "").replace("-", ".") or "agent"
    if base in RESERVED_USERNAMES:
        base = f"{base}.agent"
    return base[:140]


def unique_agent_username(name, user_model=None):
    user_model = user_model or get_user_model()
    base = agent_username_base(name)
    field = user_model.USERNAME_FIELD
    candidate, n = base, 1
    while candidate in RESERVED_USERNAMES or user_model._default_manager.filter(
        **{f"{field}__iexact": candidate}
    ).exists():
        n += 1
        candidate = f"{base}.{n}"
    return candidate


def create_agent_user(name):
    user_model = get_user_model()
    parts = (name or "").split()
    user = user_model(**{user_model.USERNAME_FIELD: unique_agent_username(name, user_model)})
    if hasattr(user, "first_name"):
        user.first_name = (parts[0] if parts else "")[:150]
    if hasattr(user, "last_name"):
        user.last_name = " ".join(parts[1:])[:150]
    user.set_unusable_password()
    user.save()
    set_agent_role(user, True)
    return user

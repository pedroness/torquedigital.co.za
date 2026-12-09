from django.contrib.auth.models import Group

ADMIN_GROUP_NAME = "Admin"
ROLLOUT_GROUP_NAME = "rollout"


def is_admin_user(user):
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_staff or user.is_superuser:
        return True
    return user.groups.filter(name=ADMIN_GROUP_NAME).exists()


def signed_in_home(user):
    """URL name an authenticated user lands on. Administrators open Enquiries."""
    return "enquiries" if is_admin_user(user) else "rollouts"


def set_administrator(user, make_admin):
    """Grant or remove the administrator role (staff flag and the Admin group).

    Removing the role also clears superuser, so the account is no longer an
    administrator by any of the checks in is_admin_user.
    """
    group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
    if make_admin:
        user.is_staff = True
        user.save(update_fields=["is_staff"])
        user.groups.add(group)
        return
    user.is_staff = False
    user.is_superuser = False
    user.save(update_fields=["is_staff", "is_superuser"])
    user.groups.remove(group)


def is_rollout_user(user):
    if not getattr(user, "is_authenticated", False) and not getattr(user, "pk", None):
        return False
    return user.groups.filter(name=ROLLOUT_GROUP_NAME).exists()


def set_rollout(user, make_rollout):
    """Grant or remove the rollout role. Only rollout users are listed under Clients."""
    group, _ = Group.objects.get_or_create(name=ROLLOUT_GROUP_NAME)
    if make_rollout:
        user.groups.add(group)
        return
    user.groups.remove(group)


AGENT_GROUP_NAME = "agent"


def is_agent_user(user):
    """Django role for agent accounts. Separate from Agent.role (the job role)."""
    if not getattr(user, "pk", None):
        return False
    return user.groups.filter(name=AGENT_GROUP_NAME).exists()


def set_agent_role(user, make_agent=True):
    group, _ = Group.objects.get_or_create(name=AGENT_GROUP_NAME)
    if make_agent:
        user.groups.add(group)
        return
    user.groups.remove(group)

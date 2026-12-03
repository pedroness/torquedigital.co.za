from django.contrib.auth.models import Group

ADMIN_GROUP_NAME = "Admin"


def is_admin_user(user):
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_staff or user.is_superuser:
        return True
    return user.groups.filter(name=ADMIN_GROUP_NAME).exists()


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

ADMIN_GROUP_NAME = "Admin"


def is_admin_user(user):
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_staff or user.is_superuser:
        return True
    return user.groups.filter(name=ADMIN_GROUP_NAME).exists()

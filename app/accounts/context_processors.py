from .permissions import is_admin_user


def nav(request):
    user = request.user
    initials = "TD"
    if getattr(user, "is_authenticated", False):
        profile = getattr(user, "client_profile", None)
        if profile is not None:
            initials = profile.initials()
        elif user.get_username():
            initials = user.get_username()[:2].upper()
    return {
        "is_admin": is_admin_user(user),
        "user_initials": initials,
    }

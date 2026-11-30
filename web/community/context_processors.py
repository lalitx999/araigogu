from .notifications import unread_count


def notifications(request):
    """Unread count for the bell in the sidebar and the community header (one indexed COUNT per page)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"unread_notifications": unread_count(user)}

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType


def ensure_admin_group_permissions(sender, **kwargs):
    if sender.label != "accounts":
        return
    user_model = get_user_model()
    content_type = ContentType.objects.get_for_model(user_model)
    permissions = Permission.objects.filter(
        content_type=content_type,
        codename__in=("add_user", "change_user", "view_user"),
    )
    admin_group, _ = Group.objects.get_or_create(name="Admin")
    admin_group.permissions.set(permissions)

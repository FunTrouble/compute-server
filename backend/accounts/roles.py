from django.contrib.auth.models import Group


USER_ROLE = "User"
ADMIN_ROLE = "Admin"
ROLE_CHOICES = (
    (USER_ROLE, USER_ROLE),
    (ADMIN_ROLE, ADMIN_ROLE),
)


def get_role_group(role: str) -> Group:
    return Group.objects.get(name=role)


def is_application_admin(user) -> bool:
    return bool(
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.groups.filter(name=ADMIN_ROLE).exists()
    )

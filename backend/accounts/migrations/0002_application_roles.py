from django.db import migrations


def create_application_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")

    user_group, _ = Group.objects.get_or_create(name="User")
    user_group.permissions.clear()

    admin_group, _ = Group.objects.get_or_create(name="Admin")
    permissions = Permission.objects.filter(
        content_type__app_label="accounts",
        content_type__model="user",
        codename__in=("add_user", "change_user", "view_user"),
    )
    admin_group.permissions.set(permissions)


def remove_application_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.filter(name__in=("User", "Admin")).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_application_roles, remove_application_roles),
    ]

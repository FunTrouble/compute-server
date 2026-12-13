from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied

from .forms import ApplicationUserChangeForm, ApplicationUserCreationForm
from .models import User
from .roles import ADMIN_ROLE


class ApplicationUserAdmin(UserAdmin):
    form = ApplicationUserChangeForm
    add_form = ApplicationUserCreationForm
    list_display = ("username", "email", "role", "is_active", "date_joined")
    list_filter = ("is_active", "groups")
    search_fields = ("username", "email")
    ordering = ("username",)

    fieldsets = (
        (None, {"fields": ("username", "password")} ),
        ("Personal info", {"fields": ("first_name", "last_name", "email")} ),
        ("Access", {"fields": ("role", "is_active")} ),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": (
            "username", "email", "password1", "password2", "role", "is_active"
        )}),
    )

    @admin.display(description="Role")
    def role(self, user):
        if user.groups.filter(name=ADMIN_ROLE).exists():
            return ADMIN_ROLE
        return "User"

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not request.user.is_superuser:
            queryset = queryset.filter(is_superuser=False)
        return queryset

    def has_view_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_view_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if obj is not None:
            if obj.is_superuser and not request.user.is_superuser:
                return False
            if obj.pk == request.user.pk and not request.user.is_superuser:
                return False
        return super().has_change_permission(request, obj)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        # Inspect the real object before the ordinary-admin queryset hides
        # technical superusers; otherwise a crafted URL could fall through to
        # an indistinguishable redirect instead of an explicit denial.
        obj = User.objects.filter(pk=object_id).first()
        if obj is not None and not self.has_change_permission(request, obj):
            raise PermissionDenied
        return super().change_view(request, object_id, form_url, extra_context)

    def has_delete_permission(self, request, obj=None):
        return False


# Roles are assigned only through the constrained user form. Removing the
# stock Group admin prevents ordinary Admin users from granting arbitrary
# Django permissions through a direct admin POST.
admin.site.unregister(Group)
admin.site.register(User, ApplicationUserAdmin)

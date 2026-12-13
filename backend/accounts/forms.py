from django import forms
from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import User
from .roles import ADMIN_ROLE, ROLE_CHOICES, USER_ROLE, get_role_group


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(required=False, label="Email")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            user.groups.set([get_role_group(USER_ROLE)])
        return user


class ApplicationUserCreationForm(UserCreationForm):
    email = forms.EmailField(required=False, label="Email")
    role = forms.ChoiceField(choices=ROLE_CHOICES, label="Role")
    is_active = forms.BooleanField(required=False, initial=True, label="Active")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "is_active")

    def _apply_role(self, user: User) -> None:
        user.is_staff = self.cleaned_data["role"] == ADMIN_ROLE
        user.save(update_fields=("is_staff",))
        user.groups.set([get_role_group(self.cleaned_data["role"])])

    def _save_m2m(self):
        super()._save_m2m()
        self._apply_role(self.instance)


class ApplicationUserChangeForm(UserChangeForm):
    role = forms.ChoiceField(choices=ROLE_CHOICES, label="Role")

    class Meta:
        model = User
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "role",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.groups.filter(name=ADMIN_ROLE).exists():
            self.fields["role"].initial = ADMIN_ROLE
        else:
            self.fields["role"].initial = USER_ROLE

    def _apply_role(self, user: User) -> None:
        # A technical superuser is managed only by createsuperuser and never
        # receives application role or privilege changes from this form.
        if user.is_superuser:
            return
        role = self.cleaned_data["role"]
        user.is_staff = role == ADMIN_ROLE
        user.save(update_fields=("is_staff",))
        user.groups.set([get_role_group(role)])

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            self._apply_role(user)
        return user

    def _save_m2m(self):
        super()._save_m2m()
        if self.instance.pk:
            self._apply_role(self.instance)

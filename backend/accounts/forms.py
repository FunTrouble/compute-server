from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    UserChangeForm,
    UserCreationForm,
)

from .models import User
from .roles import ADMIN_ROLE, ROLE_CHOICES, USER_ROLE, get_role_group


class RegistrationForm(UserCreationForm):
    username = forms.CharField(
        label="Логин",
        max_length=150,
        help_text="От 1 до 150 символов: буквы, цифры и знаки . @ + - _. ",
        error_messages={"unique": "Пользователь с таким логином уже существует."},
    )
    email = forms.EmailField(
        required=False,
        label="Электронная почта",
        help_text="Необязательно. Нужна для сброса пароля и приветственного письма.",
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].label = "Пароль"
        self.fields["password1"].help_text = (
            "Не менее 8 символов; пароль не должен быть распространённым или состоять только из цифр."
        )
        self.fields["password2"].label = "Повторите пароль"
        self.fields["password2"].help_text = "Введите тот же пароль ещё раз."
        self.fields["password2"].error_messages["password_mismatch"] = "Пароли не совпадают."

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


class RussianAuthenticationForm(AuthenticationForm):
    username = forms.CharField(label="Логин", max_length=150)
    password = forms.CharField(label="Пароль", strip=False, widget=forms.PasswordInput)

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Неверный логин или пароль. Проверьте данные и попробуйте ещё раз.",
        "inactive": "Эта учётная запись заблокирована.",
    }


class RussianPasswordChangeForm(PasswordChangeForm):
    old_password = forms.CharField(
        label="Текущий пароль", strip=False, widget=forms.PasswordInput
    )
    new_password1 = forms.CharField(
        label="Новый пароль",
        strip=False,
        widget=forms.PasswordInput,
        help_text="Не менее 8 символов; пароль не должен быть распространённым или состоять только из цифр.",
    )
    new_password2 = forms.CharField(
        label="Повторите новый пароль", strip=False, widget=forms.PasswordInput
    )


class RussianPasswordResetForm(PasswordResetForm):
    email = forms.EmailField(
        label="Электронная почта",
        help_text="Если аккаунт с таким адресом есть, мы отправим инструкцию по сбросу пароля.",
    )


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

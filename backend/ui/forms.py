from django import forms


class TaskCreateForm(forms.Form):
    task_type = forms.ChoiceField(
        label="Вычислитель",
        choices=(
            ("square", "Квадрат числа"),
            ("progress_test", "Тест с прогрессом"),
        ),
    )
    square_value = forms.IntegerField(
        label="Число",
        required=False,
        widget=forms.NumberInput(attrs={"data-field": "square"}),
    )
    steps = forms.IntegerField(
        label="Количество шагов",
        required=False,
        min_value=1,
        max_value=100,
        widget=forms.NumberInput(attrs={"data-field": "progress_test"}),
    )
    step_duration_ms = forms.IntegerField(
        label="Пауза шага, мс",
        required=False,
        min_value=0,
        max_value=10000,
        widget=forms.NumberInput(attrs={"data-field": "progress_test"}),
    )
    fail_at = forms.IntegerField(
        label="Завершить ошибкой на шаге",
        required=False,
        min_value=1,
        widget=forms.NumberInput(attrs={"data-field": "progress_test"}),
        help_text="Оставьте пустым для успешного завершения.",
    )
    time_limit_seconds = forms.IntegerField(
        label="Временной бюджет, секунд",
        required=False,
        min_value=1,
        widget=forms.NumberInput(
            attrs={"min": "1", "placeholder": "Без ограничения"}
        ),
        help_text="Очередь не расходует бюджет. Пустое поле означает отсутствие ограничения.",
    )


class ResumeForm(forms.Form):
    time_limit_seconds = forms.IntegerField(
        label="Новый временной бюджет, секунд",
        required=False,
        min_value=1,
        widget=forms.NumberInput(
            attrs={"min": "1", "placeholder": "Без ограничения"}
        ),
        help_text="Checkpoint и параметры берутся с сервера и не редактируются.",
    )

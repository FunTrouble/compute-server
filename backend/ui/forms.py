from django import forms


class TaskCreateForm(forms.Form):
    name = forms.CharField(
        label="Название задачи",
        required=False,
        max_length=200,
        help_text="Необязательно, например «Проверка сетки».",
        widget=forms.TextInput(attrs={"placeholder": "Например, тестовый расчёт"}),
    )
    task_type = forms.ChoiceField(
        label="Вычислитель",
        choices=(
            ("square", "Квадрат числа"),
            ("progress_test", "Тест с прогрессом"),
            ("factorial", "Факториал"),
            ("prime_check", "Проверка простоты"),
            ("sierpinski", "Треугольник Серпинского"),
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
    factorial_n = forms.IntegerField(
        label="n",
        required=False,
        min_value=0,
        max_value=1000,
        widget=forms.NumberInput(attrs={"data-field": "factorial"}),
    )
    factorial_step_duration_ms = forms.IntegerField(
        label="Пауза шага, мс",
        required=False,
        min_value=0,
        max_value=10000,
        widget=forms.NumberInput(attrs={"data-field": "factorial"}),
    )
    prime_number = forms.IntegerField(
        label="Проверяемое число",
        required=False,
        min_value=0,
        max_value=10**12,
        widget=forms.NumberInput(attrs={"data-field": "prime_check"}),
    )
    prime_step_duration_ms = forms.IntegerField(
        label="Пауза шага, мс",
        required=False,
        min_value=0,
        max_value=10000,
        widget=forms.NumberInput(attrs={"data-field": "prime_check"}),
    )
    sierpinski_depth = forms.IntegerField(
        label="Глубина",
        required=False,
        min_value=0,
        max_value=10,
        widget=forms.NumberInput(attrs={"data-field": "sierpinski"}),
    )
    sierpinski_step_duration_ms = forms.IntegerField(
        label="Пауза уровня, мс",
        required=False,
        min_value=0,
        max_value=10000,
        widget=forms.NumberInput(attrs={"data-field": "sierpinski"}),
    )
    frame_interval = forms.IntegerField(
        label="Сохранять каждый N-й кадр",
        required=False,
        min_value=1,
        max_value=1000,
        initial=1,
        help_text="Применяется к визуализируемому вычислителю; итоговый кадр сохраняется всегда.",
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

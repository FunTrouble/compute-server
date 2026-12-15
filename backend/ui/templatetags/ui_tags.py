import json

from django import template


register = template.Library()

STATUS_LABELS = {
    "queued": "В очереди",
    "running": "Выполняется",
    "completed": "Завершена",
    "failed": "Ошибка",
    "cancelled": "Отменена",
    "interrupted": "Прервана",
    "timed_out": "Время истекло",
}

TASK_TYPE_LABELS = {
    "square": "Квадрат числа",
    "progress_test": "Тест с прогрессом",
    "factorial": "Факториал",
    "prime_check": "Проверка простоты",
    "sierpinski": "Треугольник Серпинского",
}


@register.filter
def status_ru(value):
    return STATUS_LABELS.get(value, value)


@register.filter
def task_type_ru(value):
    return TASK_TYPE_LABELS.get(value, value)


@register.filter
def json_pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)

from django.apps import AppConfig


class JobsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "jobs"

    def ready(self):
        # The Django integration creates the application before worker startup.
        # Replace only its manager; the connector, task registry and all other
        # Procrastinate lifecycle behaviour remain unchanged.
        from procrastinate.contrib.django import procrastinate_app

        from .queue import PriorityJobManager

        # ``procrastinate.contrib.django.app`` is a proxy. Assigning through
        # it would shadow the proxy attribute instead of changing the real
        # application used by ``manage.py procrastinate worker``.
        real_app = procrastinate_app.current_app
        real_app.job_manager = PriorityJobManager(connector=real_app.connector)

from django.apps import AppConfig


class JobsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "jobs"

    def ready(self):
        # The Django integration creates the application before worker startup.
        # Replace only its manager; the connector, task registry and all other
        # Procrastinate lifecycle behaviour remain unchanged.
        from procrastinate.contrib.django import app

        from .queue import PriorityJobManager

        app.job_manager = PriorityJobManager(connector=app.connector)

from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


def create_admission_lock(apps, schema_editor):
    TaskAdmissionLock = apps.get_model("jobs", "TaskAdmissionLock")
    TaskAdmissionLock.objects.using(schema_editor.connection.alias).get_or_create(pk=1)


def remove_admission_lock(apps, schema_editor):
    TaskAdmissionLock = apps.get_model("jobs", "TaskAdmissionLock")
    TaskAdmissionLock.objects.using(schema_editor.connection.alias).filter(pk=1).delete()


class Migration(migrations.Migration):
    dependencies = [("jobs", "0002_rename_task_indexes")]

    operations = [
        migrations.AddField(
            model_name="task",
            name="progress",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="task",
            name="status",
            field=models.CharField(
                choices=[
                    ("queued", "Queued"),
                    ("running", "Running"),
                    ("completed", "Completed"),
                    ("failed", "Failed"),
                    ("cancelled", "Cancelled"),
                    ("interrupted", "Interrupted"),
                ],
                default="queued",
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.CheckConstraint(
                condition=Q(progress__isnull=True) | Q(progress__range=(0, 100)),
                name="jobs_task_progress_0_100",
            ),
        ),
        migrations.CreateModel(
            name="TaskAdmissionLock",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(primary_key=True, serialize=False),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "task admission lock",
                "verbose_name_plural": "task admission lock",
            },
        ),
        migrations.CreateModel(
            name="TaskMessage",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("text", models.TextField()),
                ("progress", models.PositiveSmallIntegerField(blank=True, null=True)),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="messages",
                        to="jobs.task",
                    ),
                ),
            ],
            options={"ordering": ("id",)},
        ),
        migrations.AddConstraint(
            model_name="taskmessage",
            constraint=models.CheckConstraint(
                condition=Q(progress__isnull=True) | Q(progress__range=(0, 100)),
                name="jobs_taskmessage_progress_0_100",
            ),
        ),
        migrations.RunPython(create_admission_lock, remove_admission_lock),
    ]

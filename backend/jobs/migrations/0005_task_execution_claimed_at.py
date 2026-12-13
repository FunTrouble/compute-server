from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("jobs", "0004_task_planning_and_checkpoints")]

    operations = [
        migrations.AddField(
            model_name="task",
            name="execution_claimed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]

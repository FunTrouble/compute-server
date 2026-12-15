from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("jobs", "0006_task_frame_interval_taskframe")]

    operations = [
        migrations.AddField(
            model_name="task",
            name="name",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
    ]

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("jobs", "0001_initial")]

    operations = [
        migrations.RenameIndex(
            model_name="task",
            new_name="jobs_task_owner_i_38f49e_idx",
            old_name="jobs_task_owner_i_7acb4b_idx",
        ),
        migrations.RenameIndex(
            model_name="task",
            new_name="jobs_task_status_dd71f2_idx",
            old_name="jobs_task_status_1c7d31_idx",
        ),
    ]

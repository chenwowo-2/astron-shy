from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agents", "0006_agentstate_current_version_id")]

    operations = [
        migrations.AddField(
            model_name="agentrun",
            name="langfuse_trace_id",
            field=models.CharField(db_index=True, default="", max_length=64),
        ),
    ]

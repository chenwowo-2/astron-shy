from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("evaluations", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="evalagentprofile",
            name="linked_dataset_ids",
            field=models.JSONField(default=list),
        ),
        migrations.AddField(
            model_name="evalreviewitem",
            name="hit_count",
            field=models.PositiveIntegerField(default=1),
        ),
    ]

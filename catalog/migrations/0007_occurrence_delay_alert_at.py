from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0006_nepali_names")]

    operations = [migrations.AddField("occurrence", "delay_alert_at", models.DateTimeField(blank=True, null=True))]

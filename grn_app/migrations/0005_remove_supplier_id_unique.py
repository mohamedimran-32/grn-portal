from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('grn_app', '0004_normalize_api_response_codes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='supplier',
            name='supplier_id',
            field=models.CharField(max_length=50),
        ),
    ]

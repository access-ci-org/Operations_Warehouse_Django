from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='JSONDocument',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('Topic', models.CharField(blank=True, db_index=True, default='', max_length=255)),
                ('About', models.CharField(blank=True, db_index=True, default='', max_length=255)),
                ('Data', models.JSONField()),
                ('ReceivedAt', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('ReceivedFrom', models.CharField(blank=True, default='', max_length=255)),
            ],
        ),
    ]

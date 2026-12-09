"""Join Workspace and owner-lifecycle migration histories without rewriting existing receipts."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("sitecontent", "0042_public_pack_type_keys"),
        ("sitecontent", "0044_owner_health_release_binding"),
    ]
    operations = []

"""Install the separately delegated local wizard worker capability."""
from django.db import migrations

from sitecontent.feature126.wizard_worker_schema import install, uninstall


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0040_owner_site_health_observation")]
    operations = [migrations.RunPython(install, uninstall)]

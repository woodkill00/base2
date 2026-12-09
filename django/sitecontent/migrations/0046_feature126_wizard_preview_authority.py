"""Install scoped local preview authorization without rewriting worker history."""
from django.db import migrations

from sitecontent.feature126.wizard_preview_schema import install, uninstall


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0045_merge_workspace_and_owner_lifecycle")]
    operations = [migrations.RunPython(install, uninstall)]

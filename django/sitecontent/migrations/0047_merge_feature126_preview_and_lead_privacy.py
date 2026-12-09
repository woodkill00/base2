"""Join the two Feature 126 leaves without changing either stored history."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("sitecontent", "0046_feature126_lead_privacy_tombstone"),
        ("sitecontent", "0046_feature126_wizard_preview_authority"),
    ]

    # This graph-only join can be unapplied without touching either sibling.
    # The lead privacy migration remains deliberately irreversible.
    operations = []

"""Do not relabel historical unbound observations; readers ignore them."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0043_feature126_release_authority")]
    operations = [
        migrations.AddField(
            model_name="ownersitehealthobservation",
            name="release_generation",
            field=models.PositiveBigIntegerField(null=True),
        ),
        migrations.AddField(
            model_name="ownersitehealthobservation",
            name="release_manifest_digest",
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name="ownersitehealthobservation",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(release_generation__isnull=True, release_manifest_digest__isnull=True)
                    | (
                        models.Q(release_generation__isnull=False, release_generation__gt=0)
                        & models.Q(
                            release_manifest_digest__isnull=False,
                            release_manifest_digest__regex=r"^[0-9a-f]{64}$",
                        )
                    )
                ),
                name="owner_health_release_binding",
            ),
        ),
    ]

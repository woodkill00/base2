"""Django-only one-shot preparatory fixture for T011."""
import os
from uuid import UUID

import django
from django.db import connection, transaction

def main():
    assert os.environ["T011_DISPOSABLE_COMPOSE"] == "yes"
    assert os.environ["ENV"] == "test" and os.environ["BASE2_EMAIL_ADAPTER"] == "disabled"
    assert os.environ["DB_HOST"] == "postgres" and os.environ["DB_NAME"] == "base2_e2e_t011_integrated"
    django.setup()
    from sitecontent.models import ContentRecord, TenantLifecycleState
    site = "journey-reference"
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        assert cursor.fetchone() == ("base2_e2e_t011_integrated",)
        cursor.execute("SELECT name FROM django_migrations WHERE app='sitecontent' AND "
                       "name='0047_merge_feature126_preview_and_lead_privacy'")
        assert cursor.fetchone() is not None
        assert not TenantLifecycleState.objects.filter(site_id=site).exists()
        TenantLifecycleState.objects.create(site_id=site, state="active", owner_ref="synthetic-owner",
                                           last_receipt_digest="1"*64)
        rows = [ContentRecord(id=UUID(int=91), site_id=site, content_type="page", slug="private-draft",
                              state="draft", version=7, title="Synthetic retained draft", body="not public")]
        for number, revision, title in ((101,1,"Original synthetic"), (201,2,"Replacement synthetic"),
                                         (301,2,"Stale competitor")):
            rows.extend(ContentRecord(id=UUID(int=number+slot), site_id=site, content_type="page",
                slug=f"case-{number}-{slot}", state="published", version=revision, title=label)
                for slot,label in enumerate((title,"About")))
        ContentRecord.objects.bulk_create(rows)
        cursor.execute("INSERT INTO public.sitecontent_lcreleasepointer(site_id,enabled) VALUES(%s,true)", (site,))

if __name__ == "__main__":
    main()

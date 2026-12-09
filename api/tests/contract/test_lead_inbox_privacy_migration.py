"""Portable exact-SQL boundary checks; behavior is tested separately on native PG."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
module_path = ROOT / "django/sitecontent/feature126/lead_privacy.py"
spec = importlib.util.spec_from_file_location("feature126_lead_privacy_test", module_path)
assert spec is not None and spec.loader is not None
privacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(privacy)


def test_privacy_upgrade_is_scoped_and_orders_parent_lock_before_late_marker_check():
    read, patch, trigger = privacy.upgraded_definitions()
    assert read.count("NOT EXISTS") == 2
    assert read.count(privacy.MARKER_TABLE) == 2
    assert patch.index("FOR UPDATE;") < patch.index(privacy.MARKER_TABLE)
    assert patch.index(privacy.MARKER_TABLE) < patch.index("INSERT INTO public.sitecontent_leadinboxstate")
    assert trigger.index("IF TG_OP='DELETE'") < trigger.index("OLD.payload <> '{}'::jsonb")
    assert "NEW.payload='{}'::jsonb" in trigger
    assert "VALUES(OLD.id) ON CONFLICT (submission_id) DO NOTHING" in trigger
    assert all(query.startswith("CREATE OR REPLACE FUNCTION public.base2_lead_inbox_") for query in (
        read, patch, trigger,
    ))
    assert all("GRANT " not in query for query in (read, patch, trigger))


def test_privacy_marker_stores_only_parent_uuid_and_inherits_canonical_deletion():
    sql = privacy.table_sql('"private_workspace"', '"private_api"')
    assert "FOREIGN KEY (submission_id)" in sql
    model = (ROOT / "django/sitecontent/migrations/0046_feature126_lead_privacy_tombstone.py").read_text()
    assert 'name="LeadInboxPrivacyTombstone"' in model and "primary_key=True" in model
    assert 'options={"default_permissions": ()}' in model
    assert "REFERENCES public.sitecontent_formsubmission(id) ON DELETE CASCADE" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert 'FROM PUBLIC, "private_workspace", "private_api"' in sql
    assert "payload" not in sql and "retained_until" not in sql
    assert "GRANT " not in sql


def test_unrecognized_historical_sql_stops_the_upgrade(tmp_path, monkeypatch):
    changed = tmp_path / "wrong.sql"
    changed.write_text(privacy._LEGACY.read_text() + "-- changed\n")
    monkeypatch.setattr(privacy, "_LEGACY", changed)
    with pytest.raises(RuntimeError, match="lead_privacy_original_contract_changed"):
        privacy.upgraded_definitions()

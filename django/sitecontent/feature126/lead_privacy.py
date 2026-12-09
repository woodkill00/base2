"""Add a private parent-lifetime marker for a canonical lead privacy scrub."""

from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path

MARKER_TABLE = "public.sitecontent_leadinboxprivacytombstone"
_PROVEN_LEGACY_SQL = "d83047458b01423e5c5cba2829d699974b7f828e587aa3b88dde6a2d899e4c52"
_LEGACY = Path(__file__).resolve().parents[1] / "migrations" / "lead_inbox.sql"
_HIDE_MARKER = f"""NOT EXISTS (
   SELECT 1 FROM {MARKER_TABLE} t WHERE t.submission_id=s.id
 )"""
_WRITE_MARKER_CHECK = f""" IF EXISTS (
   SELECT 1 FROM {MARKER_TABLE} WHERE submission_id=p_submission
 ) THEN RETURN jsonb_build_object('error','not_found'); END IF;"""
_MARK_SCRUB = f""" IF OLD.payload <> '{{}}'::jsonb AND NEW.payload='{{}}'::jsonb THEN
   INSERT INTO {MARKER_TABLE}(submission_id)
   VALUES(OLD.id) ON CONFLICT (submission_id) DO NOTHING;
 END IF;"""


def _exact(sql: str, needle: str, replacement: str, count: int) -> str:
    if sql.count(needle) != count:
        raise RuntimeError("lead_privacy_original_contract_changed")
    return sql.replace(needle, replacement)


def _definition(raw: str, name: str) -> str:
    matches = re.findall(
        rf"^CREATE FUNCTION public\.base2_lead_inbox_{name}\(.*?^\$\$;\n",
        raw,
        flags=re.MULTILINE | re.DOTALL,
    )
    if len(matches) != 1:
        raise RuntimeError("lead_privacy_original_contract_changed")
    return matches[0].replace("CREATE FUNCTION ", "CREATE OR REPLACE FUNCTION ", 1)


def upgraded_definitions() -> tuple[str, str, str]:
    """Change only the three existing capability bodies; preserve owner and grants."""
    baseline = _LEGACY.read_bytes().replace(b"\r\n", b"\n")
    if sha256(baseline).hexdigest() != _PROVEN_LEGACY_SQL:
        raise RuntimeError("lead_privacy_original_contract_changed")
    original = baseline.decode("utf-8")
    find = _definition(original, "find")
    live = "s.status NOT IN ('expired','rejected')"
    find = _exact(find, live, live + "\n     AND " + _HIDE_MARKER, 2)
    patch = _definition(original, "patch")
    locked = " IF NOT FOUND THEN RETURN jsonb_build_object('error','not_found'); END IF;"
    # The initial parent SELECT can have waited for a concurrent scrub. Check
    # the marker in a separate statement after owning the parent row lock.
    patch = _exact(patch, locked, locked + "\n" + _WRITE_MARKER_CHECK, 1)
    trigger = _definition(original, "clear_notes")
    expired = " IF NEW.status IN ('expired','rejected') OR NEW.retained_until<=clock_timestamp()"
    trigger = _exact(trigger, expired, _MARK_SCRUB + "\n" + expired, 1)
    return find, patch, trigger


def table_sql(workspace_role: str, api_role: str) -> str:
    """Accept role identifiers quoted and verified by the existing migration helper."""
    return f"""
ALTER TABLE {MARKER_TABLE}
  ADD CONSTRAINT lead_inbox_privacy_parent_fk FOREIGN KEY (submission_id)
    REFERENCES public.sitecontent_formsubmission(id) ON DELETE CASCADE;
ALTER TABLE {MARKER_TABLE} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {MARKER_TABLE} FROM PUBLIC, {workspace_role}, {api_role};
"""

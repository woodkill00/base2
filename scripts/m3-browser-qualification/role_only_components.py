"""Inert role-only witness for the isolated synthetic M3 A-on Compose pilot.

No CLI, mounts, environment toggles or product routes. The future reviewed runner
must pin the container/project and privately resolve the immutable actor IDs from
the guarded seed transaction before invoking witness(). No value from browser
storage, tokens, posted role claims or stdout may establish an actor's identity.
"""

from __future__ import annotations

import hashlib
import os
import re
from uuid import UUID

APP_TREE = "77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57"
SITE = "lead-e2e-m3-a"
A_PROFILE = "2f1e8b5eb0b67ed70538631f147f26600bea26188d5908aa551e80b3e10f7502"
SCOPES = ("role_boundary", "canonical_repository", "quiet_delivery", "owned_teardown")
STEPS = ("role_positive", "role_assignment", "role_change_ack", "role_reload_denied",
         "owner_unassigned")
FIXED = {
    "repository_identity", "runtime_scope", "workspace_identity", "invalid_input",
    "owner_detail", "before_assignment", "before_colleague_detail", "before_colleague_list",
    "before_colleague_candidates", "after_colleague_detail", "after_colleague_list",
    "after_colleague_candidates", "after_owner_unassigned", "history_changed",
    "probe_runtime_error", "profile_scope", "ledger_shape", "ledger_order", "ledger_red",
}


class PilotFailure(RuntimeError):
    pass


def guard(ok, code):
    if code not in FIXED:
        raise PilotFailure("invalid_input")
    if not ok:
        raise PilotFailure(code)


def profile_plan(compiled):
    """Project one server-owned exact input; B marker may only be seeded, never served."""
    guard(isinstance(compiled, dict) and compiled.get("app_tree") == APP_TREE
          and compiled.get("scope") == "isolated_profile_inputs_only"
          and compiled.get("browser_ran") is False, "profile_scope")
    rows = compiled.get("lanes")
    guard(isinstance(rows, list) and len(rows) == 3
          and all(isinstance(row, dict) for row in rows)
          and [(r.get("lane"), r.get("site")) for r in rows] ==
          [("a-on", SITE), ("b-on", "lead-e2e-m3-b"), ("a-off", SITE)], "profile_scope")
    expected = {
        "lane": "a-on", "site": SITE, "profile_digest": A_PROFILE,
        "web": {"VITE_SITE_PROFILE": SITE, "VITE_BASE2_LEAD_INBOX": "true",
                "VITE_SITE_CSRF_COOKIE": "m3_a_on_csrf"},
        "api": {"SITE_PROFILE": SITE, "BASE2_LEAD_INBOX_SITES": SITE,
                "BASE2_EMAIL_ADAPTER": "disabled", "CSRF_COOKIE_NAME": "m3_a_on_csrf",
                "SESSION_COOKIE_NAME": "m3_a_on_session"},
    }
    guard(rows[0] == expected and isinstance(compiled.get("profile_digests"), dict)
          and compiled["profile_digests"].get(SITE) == A_PROFILE, "profile_scope")
    return expected


def _detail_identity(value, submission):
    return isinstance(value, dict) and value.get("submissionId") == str(submission)


def _has_submission(rows, submission, *, assignee):
    return isinstance(rows, list) and sum(
        _detail_identity(row, submission) and row.get("assigneeId") == assignee
        for row in rows
    ) == 1


def _history(item):
    import json
    # Private in-memory comparison only; never include these values or digest in the receipt.
    fields, notes = item.get("fields"), item.get("notes")
    guard(isinstance(fields, (list, dict)) and isinstance(notes, list) and bool(notes),
          "owner_detail")
    return hashlib.sha256(json.dumps([item.get("formKey"), fields, notes],
                                     sort_keys=True, separators=(",", ":")).encode()).digest()


def _witness(repo, owner, colleague, submission, before):
    args = dict(site=SITE, submission=submission)
    detail = repo.find(actor=owner, **args)
    guard(_detail_identity(detail, submission) and detail.get("formKey") == "contact"
          and type(detail.get("revision")) is int and detail["revision"] >= 2
          and detail.get("status") == "in_progress" and "assigneeId" in detail, "owner_detail")
    history = _history(detail)
    choices = repo.assignees(site=SITE, actor=colleague, prefix="Synthetic Lead Pilot Colleague")
    colleague_detail = repo.find(actor=colleague, **args)
    colleague_list = repo.find(site=SITE, actor=colleague)
    if before is None:
        guard(detail["assigneeId"] == str(colleague), "before_assignment")
        guard(_detail_identity(colleague_detail, submission) and colleague_detail == detail,
              "before_colleague_detail")
        guard(_has_submission(colleague_list, submission, assignee=str(colleague)),
              "before_colleague_list")
        guard(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict)
              and choices[0].get("id") == str(colleague), "before_colleague_candidates")
        return (detail["revision"], history)
    guard(colleague_detail is None, "after_colleague_detail")
    guard(colleague_list is None, "after_colleague_list")
    guard(choices is None, "after_colleague_candidates")
    unassigned = repo.find(site=SITE, actor=owner, assignment="unassigned")
    guard(detail["assigneeId"] is None and detail["revision"] > before[0]
          and _has_submission(unassigned, submission, assignee=None), "after_owner_unassigned")
    guard(history == before[1], "history_changed")
    return "passed"


def witness(*, owner: UUID, colleague: UUID, submission: UUID, before=None):
    """Caller must already have verified image, network and canonical seed IDs.

    Invoke before and after a real owner demotion; no HTTP claim is made.
    Keep the first return value solely in private process memory.
    """
    guard(all(type(value) is UUID and value.version == 4 for value in (owner, colleague, submission))
          and len({owner, colleague, submission}) == 3
          and (before is None or (type(before) is tuple and len(before) == 2
               and type(before[0]) is int and before[0] >= 2
               and type(before[1]) is bytes and len(before[1]) == 32)), "invalid_input")
    env = os.environ
    guard(all(env.get(key) == value for key, value in {
        "ENV": "test", "DB_HOST": "postgres", "DB_PORT": "5432",
        "DB_NAME": "base2_e2e_leads_compose", "WORKSPACE_DB_USER": "m3_workspace_db",
        "SITE_PROFILE": SITE, "BASE2_LEAD_INBOX_SITES": SITE,
        "BASE2_EMAIL_ADAPTER": "disabled", "BASE2_PROCESS_ROLE": "api",
        "API_MIGRATIONS_ENABLED": "false",
    }.items()) and not env.get("DATABASE_URL") and not env.get("WORKSPACE_DATABASE_URL"),
          "runtime_scope")
    try:
        from api.db import workspace_db_conn, close_pool
        from api.repositories.lead_inbox import PostgresLeadInboxRepository
        try:
            with workspace_db_conn(tenant_id=SITE) as conn, conn, conn.cursor() as cursor:
                cursor.execute("SELECT current_database(), current_user, current_setting('app.tenant_id', true)")
                guard(cursor.fetchone() == ("base2_e2e_leads_compose", "m3_workspace_db", SITE),
                      "workspace_identity")
            return _witness(PostgresLeadInboxRepository(), owner, colleague, submission, before)
        finally:
            close_pool()
    except PilotFailure:
        raise
    except Exception:
        raise PilotFailure("probe_runtime_error") from None


def safe_ledger(checkpoints, lanes):
    """Fail closed; never forward arbitrary names, values, result payloads or detail."""
    guard(type(checkpoints) is list and type(lanes) is dict
          and set(lanes) == set(SCOPES)
          and all(type(v) is str and v in ("passed", "failed", "not_run") for v in lanes.values()),
          "ledger_shape")
    guard(tuple(checkpoints) == STEPS[:len(checkpoints)], "ledger_order")
    guard((lanes["role_boundary"] == "passed") == (tuple(checkpoints) == STEPS), "ledger_shape")
    result = {key: lanes[key] for key in SCOPES}
    failed = [key for key in SCOPES if result[key] != "passed"]
    return {"scope": "m3_a_on_role_only", "checkpoints": list(checkpoints), "scopes": result,
            "status": "failed" if failed else "passed", "first_incomplete_scope": next(iter(failed), None),
            "full_feature_verdict": False, "visual_executed": False, "http_probe_inferred": False}

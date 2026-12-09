"""Explicit local operator command to run one admitted, durable wizard attempt."""
from __future__ import annotations

import argparse
from contextlib import closing
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
from uuid import UUID

from scripts.python.site_wizard_runner import WizardError, execute_generation

SITE = re.compile(r"[a-z][a-z0-9-]{2,62}")
SOURCE = re.compile(r"[a-f0-9]{40}")


class DispatchError(ValueError):
    pass


def run_one(conn, *, site: str, attempt_id: UUID, source_commit: str, state_root: Path,
            generator=execute_generation) -> dict[str, object]:
    if not SITE.fullmatch(site) or not SOURCE.fullmatch(source_commit):
        raise DispatchError("wizard_local_dispatch_not_configured")
    identity = str(attempt_id)
    with conn, conn.cursor() as cur:
        cur.execute("SELECT public.base2_wizard_claim(%s,%s,%s)", (site, source_commit, identity))
        claimed = cur.fetchone()[0]
    if not claimed:
        raise DispatchError("wizard_attempt_unavailable")
    payload = claimed["runner_input"]
    if (claimed["attempt_id"] != identity or claimed["source_commit"] != source_commit
            or payload.get("attempt_id") != identity):
        raise DispatchError("wizard_dispatch_binding_invalid")
    try:
        result = generator(payload, source_commit=source_commit, state_root=state_root)
    except (OSError, WizardError):
        result = {"status": "failed"}
    generated = (
        result.get("status") == "generated" and result.get("stage") == "complete"
        and result.get("attempt_id") == identity and result.get("source_commit") == source_commit
        and result.get("child_id") == f"base2-child-{payload['profile_id']}"
        and isinstance(result.get("source_tree"), str) and SOURCE.fullmatch(result["source_tree"])
        and result.get("error_code") is None
    )
    terminal = "generated" if generated else "failed"
    with conn, conn.cursor() as cur:
        cur.execute("SELECT public.base2_wizard_finish(%s,%s,%s,%s)",
                    (site, identity, claimed["revision"], terminal))
        admitted = cur.fetchone()[0]
    if not admitted:
        # The private host artifact is not admitted or linked. Never print its path.
        raise DispatchError("wizard_attempt_no_longer_admitted")
    return {"attemptId": identity, "status": terminal, "previewReady": False}


def local_dsn(value: str) -> dict[str, str]:
    """Reject service aliases, host lists and any address other than literal loopback."""
    from psycopg2 import Error
    from psycopg2.extensions import parse_dsn

    try:
        options = parse_dsn(value)
        if (
            not {"host", "port", "dbname", "user", "password"} <= options.keys()
            or options.keys() - {"host", "port", "dbname", "user", "password", "sslmode"}
            or not ip_address(options["host"]).is_loopback
            or not options["port"].isdigit() or not 1 <= int(options["port"]) <= 65535
        ):
            raise ValueError
    except (Error, ValueError) as exc:
        raise DispatchError("wizard_worker_requires_loopback_database") from exc
    # A process-wide PGHOSTADDR must not redirect an otherwise valid explicit DSN.
    return {**options, "hostaddr": options["host"]}


def main() -> int:
    import psycopg2

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempt", type=UUID)
    args = parser.parse_args()
    settings = [os.environ.get(k, "") for k in (
        "BASE2_WIZARD_WORKER_DSN", "BASE2_WIZARD_PILOT_SITE",
        "BASE2_WIZARD_SOURCE_COMMIT", "BASE2_WIZARD_STATE_ROOT",
    )]
    try:
        if not all(settings):
            raise DispatchError("wizard_local_dispatch_not_configured")
        dsn, site, commit, root = settings
        with closing(psycopg2.connect(**local_dsn(dsn), connect_timeout=5, application_name="base2_wizard_local")) as conn:
            receipt = run_one(conn, site=site, attempt_id=args.attempt, source_commit=commit, state_root=Path(root))
    except DispatchError as exc:
        print(json.dumps({"errorCode": str(exc)}))
        return 2
    except psycopg2.Error:
        print(json.dumps({"errorCode": "wizard_ledger_unavailable"}))
        return 2
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt["status"] == "generated" else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Explicit local operator command to run one admitted, durable wizard attempt."""
from __future__ import annotations

import argparse
import json
import os
import re
from contextlib import closing
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

from scripts.python import site_wizard_dispatch_preview as pilot_preview
from scripts.python import site_wizard_preview as preview
from scripts.python.site_wizard_runner import WizardError, execute_generation

SITE = re.compile(r"[a-z][a-z0-9-]{2,62}")
SOURCE = re.compile(r"[a-f0-9]{40}")


class DispatchError(ValueError):
    pass


def run_one(conn, *, site: str, attempt_id: UUID, source_commit: str, state_root: Path,
            generator=execute_generation, pilot: pilot_preview.Pilot | None = None,
            emit=None) -> dict[str, object]:
    if not SITE.fullmatch(site) or not SOURCE.fullmatch(source_commit):
        raise DispatchError("wizard_local_dispatch_not_configured")
    if pilot is not None and emit is None:
        raise DispatchError("wizard_local_preview_output_required")
    if pilot is not None:
        pilot_preview.verify_checkout(source_commit)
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
    if generated and pilot is not None:
        def authorize(on_admitted=None):
            with conn, conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '3s'")
                cur.execute("SELECT public.base2_wizard_preview_allowed(%s,%s,%s,%s,%s)",
                            (site, source_commit, identity, claimed["revision"] + 1, payload["profile_id"]))
                admitted = cur.fetchone()[0] is True
                if admitted and on_admitted is not None:
                    on_admitted()
                return admitted

        pilot_preview.serve(state=state_root, payload=payload, commit=source_commit,
                            result=result, pilot=pilot, authorize=authorize, emit=emit)
        return {"attemptId": identity, "status": terminal, "previewReady": False,
                "previewStatus": "stopped"}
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
    parser.add_argument("--preview", action="store_true",
                        help="serve one loopback preview in the foreground on a disposable host")
    parser.add_argument("--node-modules", type=Path)
    parser.add_argument("--pinned-base-images", type=Path)
    args = parser.parse_args()
    if args.preview != bool(args.node_modules and args.pinned_base_images) or (
        not args.preview and (args.node_modules or args.pinned_base_images)
    ):
        parser.error("--preview requires --node-modules and --pinned-base-images")
    settings = [os.environ.get(k, "") for k in (
        "BASE2_WIZARD_WORKER_DSN", "BASE2_WIZARD_PILOT_SITE",
        "BASE2_WIZARD_SOURCE_COMMIT", "BASE2_WIZARD_STATE_ROOT",
    )]
    try:
        if not all(settings):
            raise DispatchError("wizard_local_dispatch_not_configured")
        dsn, site, commit, root = settings
        pilot = pilot_preview.Pilot.read(args.node_modules, args.pinned_base_images) if args.preview else None
        with closing(psycopg2.connect(**local_dsn(dsn), connect_timeout=5, application_name="base2_wizard_local")) as conn:
            receipt = run_one(
                conn, site=site, attempt_id=args.attempt, source_commit=commit,
                state_root=Path(root), pilot=pilot,
                emit=lambda value: print(json.dumps(value, sort_keys=True), flush=True),
            )
    except DispatchError as exc:
        print(json.dumps({"errorCode": str(exc)}))
        return 2
    except (preview.EngineError, preview.PreviewCleanupError) as exc:
        print(json.dumps({"status": "failed", **preview.safe_failure(exc)}, sort_keys=True))
        return 2
    except preview.PreviewError as exc:
        print(json.dumps({"errorCode": str(exc)}))
        return 2
    except (OSError, ValueError):
        print(json.dumps({"errorCode": "wizard_local_preview_unavailable"}))
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"status": "interrupted", "previewReady": False}))
        return 130
    except psycopg2.Error:
        print(json.dumps({"errorCode": "wizard_ledger_unavailable"}))
        return 2
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt["status"] == "generated" else 1


if __name__ == "__main__":
    raise SystemExit(main())

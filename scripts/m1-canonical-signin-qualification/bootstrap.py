"""Private container launch half for the opt-in canonical local HTTPS fixture."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import threading
from hashlib import sha256
from uuid import UUID

FIXTURE = Path("/m1")
PORT = 18467
APP = Path("/app")
MODULES = ("wizard_preview_admission", "wizard_preview_local_broker")
CODES = frozenset({
    "canonical_invoked", "canonical_mfa_required", "canonical_contract_mismatch",
    "canonical_mfa_omitted", "canonical_mfa_completed", "canonical_refresh_retired",
    "canonical_mfa_branch_missing", "canonical_wrong_owner_role", "canonical_owner_confirmed",
    "canonical_mfa_code_denied", "canonical_unexpected_http", "canonical_unexpected_internal",
    "canonical_owner_witness", "canonical_denied", "canonical_fixture_error",
})
EXPECTED = {
    "wizard_preview_admission": "8f07d619dcd9a51239f4ac889feb995071cfed5ea976a69757c2336dc0894eb4",
    "wizard_preview_local_broker": "5b5131d89f45e46a9a36642fcae059015ec48e6eff33df7c6ace5e18911bb7b4",
}


def check(value):
    if not value:
        raise RuntimeError("canonical_fixture_guard")


def load_fixture_file(name):
    fqname = "api.security." + name
    check(fqname not in sys.modules)
    path = FIXTURE / "security" / (name + ".py")
    source = path.read_bytes()
    check(sha256(source).hexdigest() == EXPECTED[name])
    spec = importlib.util.spec_from_file_location(fqname, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[fqname] = module
    exec(compile(source, str(path), "exec"), module.__dict__)


def main() -> int:
    check(os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH") == "1"
          and os.environ.get("ENV") == "test" and os.environ.get("DB_HOST") == "postgres"
          and os.environ.get("DB_NAME") == "base2_m1_canonical_fixture"
          and os.environ.get("DB_USER") == "m1_api_runtime")
    check(not any(x.startswith("RATE_LIMIT_AUTH_") for x in os.environ))
    check(Path(sys.path[0]).resolve() == FIXTURE)
    import api.security
    check(all(Path(path).resolve() == APP / "api" / "security" for path in api.security.__path__))
    for name in MODULES:
        load_fixture_file(name)
    from api.security.wizard_preview_local_broker import BrowserRequestProofs, EnrolledContext, Endpoint
    from api.db import db_conn
    from api.redis_client import ping
    from api.settings import settings
    from canonical_fixture_portal import make_portal

    check(not settings.AUTH_REFRESH_COOKIE
          and os.environ.get("BASE2_EMAIL_ADAPTER") == "disabled" and ping())
    with db_conn(tenant_id="m1-fixture-a") as db, db.cursor() as cur:
        cur.execute("SELECT current_database(),current_user")
        check(cur.fetchone() == ("base2_m1_canonical_fixture", "m1_api_runtime"))
    raw = sys.stdin.buffer.readline(1025)
    check(0 < len(raw) <= 1024 and raw.endswith(b"\n"))
    config = json.loads(raw)
    check(set(config) == {"context", "keys", "leaf_sha256"}
          and re.fullmatch("[a-f0-9]{64}", config["leaf_sha256"])
          and set(config["keys"]) == {"portal", "a", "b"}
          and all(re.fullmatch("[a-f0-9]{64}", k) for k in config["keys"].values()))
    keys = {k: bytes.fromhex(value) for k, value in config["keys"].items()}
    check(len(set(keys.values())) == 3)
    peers = {k: sha256(value).hexdigest() for k, value in keys.items()}
    enrollment = EnrolledContext(UUID(config["context"]), peers)
    proof = BrowserRequestProofs(enrollment, keys)
    endpoint = Endpoint("127.0.0.1", PORT, config["leaf_sha256"])
    lock = threading.Lock()
    count = 0

    def diagnostic(code):
        nonlocal count
        with lock:
            check(code in CODES and count < 64)
            count += 1
            print(code, flush=True)

    def consume_witness(scene, witness):
        # The phase-one browser case only observes successful login. Never
        # persist/process-export a witness or claim preview access here.
        check(scene in ("owner_a", "owner_b") and witness.owner.int > 0)

    with make_portal(endpoint, FIXTURE / "tls/leaf.pem", FIXTURE / "tls/leaf.key",
          proof, peers["portal"], consume_witness, diagnostic) as server:
        runner = threading.Thread(target=server.serve_forever, daemon=True)
        runner.start()
        print("m1_tls_fixture_ready", flush=True)
        request = sys.stdin.buffer.readline(9)
        server.shutdown()
        runner.join(3)
        check(request == b"stop\n" and not runner.is_alive())
    print("m1_tls_fixture_stopped", flush=True)
    return 0


if __name__ == "__main__":
    try:
        outcome = main()
    except Exception:
        print("m1_tls_fixture_failed", flush=True)
        outcome = 2
    raise SystemExit(outcome)

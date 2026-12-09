"""Disposable canonical auth-course seed; accepts secrets over a private pipe."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from uuid import uuid4

import psycopg2
from api.auth.passwords import hash_password
from api.security.secret_box import SecretBox

USERS = {
    "owner_a": ("m1-owner-a@example.invalid", "m1-fixture-a", "owner"),
    "owner_b": ("m1-owner-b@example.invalid", "m1-fixture-b", "owner"),
    "admin_a": ("m1-admin-a@example.invalid", "m1-fixture-a", "admin"),
}
DB_NAME = "base2_m1_canonical_fixture"


def require(flag):
    if not flag:
        raise RuntimeError("fixture_guard")


def seed(config):
    require(os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH") == "1"
            and os.environ.get("ENV") == "test")
    require(set(config) == {"accounts"} and set(config["accounts"]) == set(USERS))
    rows = []
    for scene, plan in USERS.items():
        row = config["accounts"][scene]
        require(set(row) == {"password", "totp"})
        require(isinstance(row["password"], str)
                and re.fullmatch("[A-Za-z0-9_+=-]{24,100}", row["password"]))
        require(isinstance(row["totp"], str) and re.fullmatch("[A-Z2-7]{32}", row["totp"]))
        require(len(base64.b32decode(row["totp"])) == 20)
        rows.append((plan, row["password"], row["totp"]))
    require(len({row[1] for row in rows}) == len(rows)
            and len({row[2] for row in rows}) == len(rows))
    require(os.environ["POSTGRES_DB"] == DB_NAME and os.environ["POSTGRES_USER"] == "m1_seed_owner")
    box = SecretBox(os.environ["IDENTITY_ENCRYPTION_KEY"])
    # This command runs only in isolated Compose after the caller attests its
    # topology; separate seed process never shares the superuser with auth.
    with psycopg2.connect(host="postgres", port=5432, dbname=DB_NAME,
           user="m1_seed_owner", password=os.environ["POSTGRES_PASSWORD"],
           connect_timeout=3, options="-c statement_timeout=5000") as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_user")
        require(cur.fetchone() == (DB_NAME, "m1_seed_owner"))
        for table in ("api_auth_users", "api_identity_organizations", "api_identity_memberships",
                      "api_identity_authenticators"):
            # All table names originate strictly in the literal tuple.
            cur.execute("SELECT EXISTS (SELECT 1 FROM " + table + ")")
            require(cur.fetchone() == (False,))
        orgs = {}
        for (email, site, role), password, totp in rows:
            oid = orgs.get(site)
            if oid is None:
                oid = orgs[site] = str(uuid4())
                cur.execute("INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES(%s,%s,%s)",
                            (oid, site, "Synthetic M1 login fixture"))
            uid = str(uuid4())
            cur.execute(
                "INSERT INTO api_auth_users(id,email,password_hash,is_active,is_email_verified,display_name) "
                "VALUES(%s,%s,%s,TRUE,TRUE,%s)",
                (uid, email, hash_password(password), "Synthetic M1 login fixture"),
            )
            cur.execute(
                "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES(%s,%s,%s)",
                (oid, uid, role),
            )
            cur.execute(
                "INSERT INTO api_identity_authenticators(id,user_id,kind,credential_id,secret_ciphertext,is_active) "
                "VALUES(%s,%s,'totp','',%s,TRUE)",
                (str(uuid4()), uid, box.encrypt(totp)),
            )
        cur.execute(
            "SELECT count(*) FROM api_identity_authenticators "
            "WHERE kind='totp' AND is_active=TRUE AND secret_ciphertext IS NOT NULL"
        )
        require(cur.fetchone() == (3,))


def main():
    try:
        raw = sys.stdin.buffer.read(2049)
        require(0 < len(raw) <= 2048)
        seed(json.loads(raw))
    except Exception:
        print("m1_seed_failed")
        return 1
    print("m1_seed_ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

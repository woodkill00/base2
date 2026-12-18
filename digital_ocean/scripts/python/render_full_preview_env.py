#!/usr/bin/env python3
"""Render a private full-preview Compose environment without emitting secrets."""

from __future__ import annotations

import argparse
import tempfile
import re
from pathlib import Path

from digital_ocean.scripts.python.deploy_config import parse_env_text
from digital_ocean.scripts.python.full_preview_policy import DEFAULT_PROFILE, SITE_PROFILES, PolicyError, validate_owner_cidrs
from digital_ocean.scripts.python.render_live_canary_env import render as render_private_base, write_private_env


AUTH = re.compile(r"^[A-Za-z0-9._-]{1,64}:(?:\$apr1\$[^\s:]{3,128}|\$2[aby]\$[0-9]{2}\$[^\s:]{53})$")
DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
EMAIL = re.compile(r"^[^\s@]{1,128}@[^\s@]{1,128}$")
USERNAME = re.compile(r"^[A-Za-z0-9._@+-]{1,150}$")


class RenderError(ValueError): pass


def _auth(value: str, label: str) -> str:
    if not isinstance(value, str) or "\n" in value or "\r" in value or not AUTH.fullmatch(value):
        raise RenderError(f"{label} basic-auth value is invalid")
    return value.replace("$", "$$")


def _application_value(value: str, label: str, *, pattern: re.Pattern | None = None) -> str:
    if not isinstance(value, str) or not value or len(value) > 512 or "\n" in value or "\r" in value:
        raise RenderError(f"{label} is invalid")
    if pattern is not None and not pattern.fullmatch(value):
        raise RenderError(f"{label} is invalid")
    return value


def render(source: Path, target: Path, domain: str, project: str, owner_cidrs: list[str], *, operator_basic_auth: str, flower_basic_auth: str, django_username: str, django_email: str, django_password: str, pgadmin_email: str, pgadmin_password: str, google_client_id_file: Path | None = None,
           site_profile: str = DEFAULT_PROFILE) -> dict:
    if site_profile not in SITE_PROFILES:
        raise RenderError("unknown preview site profile")
    from digital_ocean.scripts.python.google_preview_config import read_client_id
    client_id = read_client_id(google_client_id_file) if google_client_id_file is not None else 'disabled'
    domain = str(domain).strip().lower()
    if not DOMAIN.fullmatch(domain):
        raise RenderError("preview domain is invalid")
    try:
        cidrs = validate_owner_cidrs(owner_cidrs)
    except PolicyError as exc:
        raise RenderError(str(exc)) from exc
    operator = _auth(operator_basic_auth, "operator")
    flower = _auth(flower_basic_auth, "flower")
    django_username = _application_value(django_username, "Django username", pattern=USERNAME)
    django_email = _application_value(django_email, "Django email", pattern=EMAIL)
    django_password = _application_value(django_password, "Django password")
    pgadmin_email = _application_value(pgadmin_email, "pgAdmin email", pattern=EMAIL)
    pgadmin_password = _application_value(pgadmin_password, "pgAdmin password")
    if operator.split(":", 1)[1] == flower.split(":", 1)[1]:
        raise RenderError("operator and Flower credentials must be independent")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        staging = Path(directory) / "base.env"
        render_private_base(source, staging, domain, project)
        values = parse_env_text(staging.read_text(encoding="utf-8"))
    values.update({
        "PROJECT_NAME": project,
        "COMPOSE_PROJECT_NAME": project,
        "WEBSITE_DOMAIN": domain,
        "SITE_PROFILE": site_profile,
        "TRAEFIK_PREVIEW_MODE": "full-preview",
        "TRAEFIK_CANARY_MODE": "false",
        "TRAEFIK_CERT_RESOLVER": "le-staging",
        "API_DOCS_ENABLED": "true",
        "OWNER_ALLOWLIST_CSV": ",".join(cidrs),
        "DJANGO_ADMIN_ALLOWLIST": cidrs[0],
        "PGADMIN_ALLOWLIST": cidrs[0],
        "FLOWER_ALLOWLIST": cidrs[0],
        "DJANGO_ALLOWED_HOSTS": f"{domain},admin.{domain},django,api",
        "DJANGO_CSRF_TRUSTED_ORIGINS": f"https://admin.{domain}",
        "CORS_ALLOW_ORIGINS": f"https://{domain}",
        "FRONTEND_URL": f"https://{domain}",
        "TRAEFIK_DASH_BASIC_USERS": operator,
        "FLOWER_BASIC_USERS": flower,
        "USER_MAIN_NAME": django_username,
        "USER_MAIN_EMAIL": django_email,
        "TP_DJANGO_SUPERUSER_PASSWORD": django_password,
        "PGADMIN_DEFAULT_EMAIL": pgadmin_email,
        "TP_PGADMIN_PASSWORD": pgadmin_password,
        "PGADMIN_CONFIG_PROXY_X_FOR_COUNT": "1",
        "PGADMIN_CONFIG_PROXY_X_PROTO_COUNT": "1",
        "PGADMIN_CONFIG_PROXY_X_HOST_COUNT": "1",
        "PGADMIN_CONFIG_SESSION_COOKIE_SECURE": "True",
        "GOOGLE_OAUTH_ENABLED": "true" if google_client_id_file is not None else "false",
        "GOOGLE_OAUTH_CLIENT_ID": client_id,
        "REACT_APP_GOOGLE_CLIENT_ID": client_id,
        # Only the existing GIS ID-token popup is admitted. Do not activate the
        # separate unfinished authorization-code callback via template defaults.
        "GOOGLE_OAUTH_CLIENT_SECRET": "",
        "GOOGLE_OAUTH_REDIRECT_URI": "",
    })
    write_private_env(target, "".join(f"{key}={value}\n" for key, value in values.items()))
    return {"ok": True, "mode": "full-preview", "secretValuesEmitted": 0, "ownerCidrCount": len(cidrs)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-profile", choices=SITE_PROFILES, default=DEFAULT_PROFILE)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--owner-cidr", action="append", required=True)
    parser.add_argument("--operator-basic-auth-file", type=Path, required=True)
    parser.add_argument("--flower-basic-auth-file", type=Path, required=True)
    parser.add_argument("--django-username-file", type=Path, required=True)
    parser.add_argument("--django-email-file", type=Path, required=True)
    parser.add_argument("--django-password-file", type=Path, required=True)
    parser.add_argument("--pgadmin-email-file", type=Path, required=True)
    parser.add_argument("--pgadmin-password-file", type=Path, required=True)
    parser.add_argument("--google-client-id-file", type=Path)
    args = parser.parse_args(argv)
    operator = args.operator_basic_auth_file.read_text(encoding="utf-8").strip()
    flower = args.flower_basic_auth_file.read_text(encoding="utf-8").strip()
    receipt = render(
        args.source, args.target, args.domain, args.project, args.owner_cidr,
        operator_basic_auth=operator, flower_basic_auth=flower,
        django_username=args.django_username_file.read_text(encoding="utf-8").strip(),
        django_email=args.django_email_file.read_text(encoding="utf-8").strip(),
        django_password=args.django_password_file.read_text(encoding="utf-8").strip(),
        pgadmin_email=args.pgadmin_email_file.read_text(encoding="utf-8").strip(),
        pgadmin_password=args.pgadmin_password_file.read_text(encoding="utf-8").strip(),
        google_client_id_file=args.google_client_id_file, site_profile=args.site_profile,
    )
    print('{"mode":"full-preview","ok":true,"ownerCidrCount":%d,"secretValuesEmitted":0}' % receipt["ownerCidrCount"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

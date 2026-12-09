"""A-on-only topology supplement; review-only, no entry point."""
import copy
import os
import secrets
from pathlib import Path

from .profile_adapter import SITE_A
from .role_only_components import profile_plan, guard as component_guard

LANE = "a-on"
PORT = 8441
SERVICES = frozenset(("postgres", "redis", "roles", "api-migrate", "django",
                      "seed", "edge", "api-a-on"))


def guard(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def one_a_topology(original, compiled, edge_image, fixture, seed_env):
    row = profile_plan(compiled)
    config = copy.deepcopy(original)
    services = config["services"]
    guard(set(services) == (SERVICES - {"seed", "edge", "api-a-on"}) | {"api-on", "api-off", "probe"},
          "one_a_unexpected_backend_services")
    common = services.pop("api-on")
    del services["api-off"], services["probe"], services["django"]["volumes"]
    env = common["environment"]
    env.update(row["api"], AUTH_REFRESH_COOKIE="true", COOKIE_SECURE="true", COOKIE_SAMESITE="Lax",
               JWT_ISSUER="m3-browser-a-on", JWT_AUDIENCE="m3-browser-a-on", JWT_SECRET=secrets.token_hex(32))
    services["api-a-on"] = common
    private = dict(platform="linux/amd64", pull_policy="never", cap_drop=["ALL"],
                   read_only=True, tmpfs=["/tmp"], security_opt=["no-new-privileges:true"])
    services["seed"] = {**private, "image": common["image"], "network_mode": "service:postgres",
                         "entrypoint": ["python", "/m3-seed.py"], "environment": seed_env,
                         "volumes": [str(fixture / "seed.py") + ":/m3-seed.py:ro"]}
    services["edge"] = {**private, "image": edge_image, "networks": ["isolated"],
                         "user": f"{os.getuid()}:{os.getgid()}",
                         "entrypoint": ["nginx","-c","/m3/nginx.conf","-g","daemon off;"],
                         "volumes": [str(fixture / "edge") + ":/m3:ro"]}
    health = services["postgres"]["healthcheck"]["test"]
    guard(health[:2] == ["CMD","pg_isready"], "one_a_postgres_health")
    services["postgres"]["healthcheck"]["test"] = health[:2] + ["-h","127.0.0.1"] + health[2:]
    return config


def audit(rendered, fixture, canonical_bootstrap, *, api_image, django_image, edge_image, postgres, redis):
    services = rendered["services"]
    guard(set(services) == SERVICES and set(rendered["networks"]) == {"isolated"}
          and rendered["networks"]["isolated"].get("internal") is True
          and not rendered["networks"]["isolated"].get("external")
          and set(rendered["volumes"]) == {"pgdata"}
          and not rendered["volumes"]["pgdata"].get("external"), "one_a_network_scope")
    expected = dict(postgres=postgres, redis=redis, roles=postgres, django=django_image, edge=edge_image,
                    seed=api_image, **{"api-migrate":api_image, "api-a-on":api_image})
    binds = {"roles": (canonical_bootstrap.resolve(), "/m3-bootstrap.sh"),
             "redis": ((fixture / "redis.conf").resolve(), "/m3-redis.conf"),
             "edge": ((fixture / "edge").resolve(), "/m3"),
             "seed": ((fixture / "seed.py").resolve(), "/m3-seed.py")}
    for name, svc in services.items():
        guard(svc["image"] == expected[name] and svc.get("platform") == "linux/amd64"
              and svc.get("pull_policy") == "never"
              and not any(svc.get(k) for k in ("ports", "expose", "build", "privileged",
                                               "devices", "external_links", "extra_hosts")),
              "one_a_service_scope")
        if name == "seed":
            guard(svc.get("network_mode") == "service:postgres" and not svc.get("networks"),
                  "one_a_seed_network")
        else:
            guard(set(svc.get("networks", {})) == {"isolated"} and not svc.get("network_mode"),
                  "one_a_service_network")
        mounts = svc.get("volumes") or []
        if name in binds:
            guard(len(mounts) == 1 and mounts[0]["type"] == "bind" and mounts[0].get("read_only") is True
                  and (Path(mounts[0]["source"]).resolve(), mounts[0]["target"]) == binds[name],
                  "one_a_mount_scope")
        elif name == "postgres":
            guard(len(mounts) == 1 and mounts[0]["type"] == "volume"
                  and mounts[0]["source"] == "pgdata", "one_a_mount_scope")
        else:
            guard(not mounts, "one_a_mount_scope")
    env = services["api-a-on"]["environment"]
    guard(all(env.get(k) == v for k, v in dict(SITE_PROFILE=SITE_A, BASE2_LEAD_INBOX_SITES=SITE_A,
          BASE2_EMAIL_ADAPTER="disabled", BASE2_PROCESS_ROLE="api", API_MIGRATIONS_ENABLED="false",
          AUTH_REFRESH_COOKIE="true", COOKIE_SECURE="true", COOKIE_SAMESITE="Lax").items())
          and env.get("DB_USER") != services["postgres"]["environment"]["POSTGRES_USER"]
          and services["postgres"]["healthcheck"]["test"][:4] == ["CMD","pg_isready","-h","127.0.0.1"],
          "one_a_runtime_guard")

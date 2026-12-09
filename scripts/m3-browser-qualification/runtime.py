"""Build/render the narrow M3 browser pilot; never dispatch CI."""

import copy
import ipaddress
import os
import secrets
from pathlib import Path
import socketserver
import socket
import threading

from .profile_adapter import SITE_A, SITE_B

LANES = (("a-on", SITE_A), ("b-on", SITE_B), ("a-off", SITE_A))
LOOPBACK = "127.0.0.1"
INTERNAL_TLS_PORTS = (8441, 8442, 8443)


def guard(ok, code):
    if not ok:
        raise RuntimeError(code)


def browser_services(original, lane_inputs, edge_image, fixture, seed_env):
    """Extend the proved backend topology only with the three guarded browser lanes."""
    config = copy.deepcopy(original)
    services = config["services"]
    common = services.pop("api-on")
    services.pop("api-off")
    services.pop("probe")
    # No runtime probe from the backend trial or duplicate migrations.
    services["django"].pop("volumes")
    for lane, profile in LANES:
        override = next(row for row in lane_inputs if row["lane"] == lane)
        guard(override["site"] == profile, "m3_lane_profile")
        service = copy.deepcopy(common)
        service["environment"].update(override["api"], AUTH_REFRESH_COOKIE="true",
                                      COOKIE_SECURE="true", COOKIE_SAMESITE="Lax",
                                      JWT_ISSUER="m3-browser-" + lane, JWT_AUDIENCE="m3-browser-" + lane,
                                      JWT_SECRET=secrets.token_hex(32))
        services["api-" + lane] = service
    # This one-shot helper is the unchanged seed. It shares only the private PostgreSQL
    # network namespace so that the real seed can keep its explicit loopback DB guard.
    services["seed"] = {
        "image": common["image"], "platform": "linux/amd64", "pull_policy": "never",
        "network_mode": "service:postgres", "entrypoint": ["python", "/m3-seed.py"],
        "volumes": [str(fixture / "seed.py") + ":/m3-seed.py:ro"],
        "environment": seed_env, "cap_drop": ["ALL"], "read_only": True,
        "tmpfs": ["/tmp"], "security_opt": ["no-new-privileges:true"],
    }
    services["edge"] = {
        "image": edge_image, "platform": "linux/amd64", "pull_policy": "never",
        "networks": ["isolated"], "user": f"{os.getuid()}:{os.getgid()}",
        "entrypoint": ["nginx", "-c", "/m3/nginx.conf", "-g", "daemon off;"],
        "read_only": True, "tmpfs": ["/tmp"], "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"], "volumes": [str(fixture / "edge") + ":/m3:ro"],
    }
    return config


def audit_compose(render, fixture, lane_inputs):
    expected = {"postgres", "redis", "roles", "api-migrate", "django", "seed", "edge"}
    expected.update("api-" + lane for lane, _ in LANES)
    services = render["services"]
    guard(set(services) == expected and set(render["networks"]) == {"isolated"}
          and render["networks"]["isolated"].get("internal") is True
          and set(render["volumes"]) == {"pgdata"}
          and not render["volumes"]["pgdata"].get("external"), "m3_compose_scope")
    known_mounts = {(fixture / "edge").resolve(), (fixture / "seed.py").resolve()}
    # Original backend recipe retains a private Redis conf and its canonical role bootstrap.
    for name, service in services.items():
        guard(service.get("platform") == "linux/amd64" and service.get("pull_policy") == "never"
              and not any(service.get(k) for k in ("ports", "expose", "build", "privileged",
                                                   "devices", "external_links")),
              "m3_compose_exposure")
        if name == "seed":
            guard(service.get("network_mode") == "service:postgres" and not service.get("networks"),
                  "m3_seed_network_namespace")
        else:
            guard(set(service.get("networks", {})) == {"isolated"} and not service.get("network_mode"),
                  "m3_compose_network")
        for mount in service.get("volumes", ()):
            if name == "postgres":
                guard(mount["type"] == "volume" and mount["source"] == "pgdata", "m3_postgres_mount")
                continue
            source = Path(mount["source"]).resolve()
            exact_previous = (name == "roles" and mount["target"] == "/m3-bootstrap.sh"
                              and source.name == "bootstrap-workspace-role.sh") or (
                              name == "redis" and mount["target"] == "/m3-redis.conf"
                              and source == fixture / "redis.conf")
            guard(mount["type"] == "bind" and mount.get("read_only") is True
                  and (source in known_mounts or exact_previous)
                  and mount["target"] in {"/m3", "/m3-seed.py", "/m3-bootstrap.sh", "/m3-redis.conf"},
                  "m3_unknown_mount")
    for source in lane_inputs:
        service = services["api-" + source["lane"]]
        env = service["environment"]
        guard(all(env.get(key) == value for key, value in source["api"].items())
              and all(env[key] == "true" for key in ("AUTH_REFRESH_COOKIE", "COOKIE_SECURE"))
              and env["COOKIE_SAMESITE"] == "Lax" and env["BASE2_PROCESS_ROLE"] == "api"
              and env["API_MIGRATIONS_ENABLED"] == "false"
              and env["DB_USER"] != services["postgres"]["environment"]["POSTGRES_USER"],
              "m3_insecure_browser_api")
    guard(len({services["api-" + lane]["image"] for lane, _ in LANES}) == 1, "m3_api_image_drift")


def nginx_config(lane_inputs, canonical):
    blocks = []
    anchors = ("server {", "listen 8080;", "server_name _;", "/usr/share/nginx/html", "http://api:5001")
    guard(all(canonical.count(item) == 1 for item in anchors) and
          "Content-Security-Policy" in canonical and "script-src 'self'" in canonical,
          "m3_unknown_nginx_source")
    prefix, block = canonical.split("server {", 1)
    for (lane, profile), port in zip(LANES, INTERNAL_TLS_PORTS, strict=True):
        guard(next(row for row in lane_inputs if row["lane"] == lane)["site"] == profile,
              "m3_edge_lane_profile")
        config = block.replace("listen 8080;", f"""listen {port} ssl;
            ssl_certificate /m3/{lane}.crt;
            ssl_certificate_key /m3/{lane}.key;
            ssl_protocols TLSv1.2 TLSv1.3;
            location = /__m3_fixture__/axe.js {{
                alias /m3/axe.min.js;
                default_type application/javascript;
            }}""").replace("server_name _;", "server_name 127.0.0.1;").replace(
                  "/usr/share/nginx/html", f"/m3/web-{lane}").replace("http://api:5001", f"http://api-{lane}:5001")
        blocks.append("server {" + config)
    return ("pid /tmp/nginx.pid; error_log /dev/null; events { worker_connections 128; }"
            "http { include /etc/nginx/mime.types; access_log off; server_tokens off;"
            "client_body_temp_path /tmp/body; proxy_temp_path /tmp/proxy;"
            "fastcgi_temp_path /tmp/fastcgi; uwsgi_temp_path /tmp/uwsgi; scgi_temp_path /tmp/scgi;"
            + prefix + "".join(blocks) + "}")


def exact_host_endpoint(inspect, network, expected_id, expected_image, subnet):
    guard(inspect["Id"] == expected_id and inspect["Image"] == expected_image
          and set(inspect["NetworkSettings"]["Networks"]) == {network}
          and inspect["State"]["Running"] is True, "m3_edge_container_binding")
    guard(not any(inspect["NetworkSettings"].get("Ports", {}).values()), "m3_edge_port_published")
    address = ipaddress.IPv4Address(inspect["NetworkSettings"]["Networks"][network]["IPAddress"])
    guard(address in ipaddress.IPv4Network(subnet) and address.is_private
          and not address.is_loopback, "m3_edge_bridge_binding")
    return str(address)


class PrivateEdgeRelay(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, upstream, port):
        guard(port in INTERNAL_TLS_PORTS and ipaddress.IPv4Address(upstream).is_private
              and not ipaddress.IPv4Address(upstream).is_loopback, "m3_invalid_relay_target")
        self.destination = (upstream, port)
        self.gate = threading.BoundedSemaphore(24)
        super().__init__((LOOPBACK, 0), _Relay)

    def process_request(self, request, client_address):
        if not self.gate.acquire(blocking=False):
            self.shutdown_request(request)
            return
        return super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.gate.release()

    def handle_error(self, request, client_address):
        # HTTP bytes or request bodies never go to output.
        pass


class _Relay(socketserver.BaseRequestHandler):
    def handle(self):
        import selectors
        with socket.create_connection(self.server.destination, timeout=4) as upstream:
            self.request.settimeout(5)
            upstream.settimeout(5)
            with selectors.DefaultSelector() as selected:
                selected.register(self.request, selectors.EVENT_READ, upstream)
                selected.register(upstream, selectors.EVENT_READ, self.request)
                remaining = 32 * 1024 * 1024
                while remaining > 0:
                    active = selected.select(timeout=35)
                    if not active:
                        return
                    for key, _ in active:
                        buf = key.fileobj.recv(min(65536, remaining))
                        if not buf:
                            return
                        key.data.sendall(buf)
                        remaining -= len(buf)

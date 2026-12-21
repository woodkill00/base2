"""Loopback HTTP and durable worker proof; no production credentials or fixture-ready rows."""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPCookieProcessor, ProxyHandler, Request, build_opener

SITE = "base2-obsidian"
FILE_ROOT = "api/experiments/mediainfo/fixtures/audio-admission"
POS_FILE = "vorbis-mixed-rate-chain.ogg"
POS_SHA = "95266d11ac95f224738c3cb314f436eb777dd51e6637c6b15f4e95da2e34ae21"
NEG_FILE = "truncated-mp3-fixture.mp3"
NEG_BLOB = "a68ac2560bc8e9b02cfd59b6c4681d7eb09624e2"
VALID_STATUS = {"pending", "quarantined", "ready", "rejected", "failed", "accepted", "purged"}
# Full negative qualification waits for the real worker to exhaust retries.
# Base2 allows three 90s inspection calls, two 15s/30s backoffs and three
# 15s beat intervals. A 30s cushion covers startup/polling around those bounds.
FIRST_RESULT_SECONDS = 125
NEGATIVE_RETRY_BUDGET_SECONDS = (3 * 90) + 15 + 30 + (3 * 15) + 30
VALID_JOB_STATE = {"queued", "leased", "running", "retryable", "failed", "cancelled", "succeeded", "completed"}
SAFE_DURABLE_ERROR = {
    "media_decoder_failed", "media_decoder_response_invalid", "media_inspection_rejected",
    "media_inspector_dependency_unavailable", "media_inspector_timeout",
    "media_inspector_response_invalid", "media_scanner_unavailable",
    "media_scanner_definitions_stale", "media_dependency_unavailable", "media_scan_superseded",
}
SAFE_HTTP_ERROR = {
    "media_upload_capacity_exhausted", "media_dependency_unavailable",
    "media_integrity_failed", "media_policy_rejected", "media_upload_timeout",
    "media_rate_limit_exceeded", "media_rate_limit_unavailable", "media_not_found",
    "media_upload_grant_invalid", "media_media_signature_invalid",
}


class Failure(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check(predicate, code):
    if not predicate:
        raise Failure(code)


def safe_status(value):
    return value if value in VALID_STATUS else "unknown"


def media_bytes(path, size):
    with path.open("rb") as stream:
        value = stream.read(size + 1)
    check(len(value) == size, "fixture-size")
    return value


class Proof:
    def __init__(self, target, source, image, log, compose):
        self.target, self.source, self.image, self.log, self.compose = target, source, image, log, compose
        self.cookies = http.cookiejar.CookieJar()
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(self.cookies))
        self.token = None
        self.stage = "initialization"

    def evidence(self, stage, **safe_fields):
        with self.log.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"schemaVersion": 1, "sourceCommit": self.source,
                                  "imageId": self.image, "stage": stage, **safe_fields}, sort_keys=True) + "\n")

    def http(self, method, route, expected, *, payload=None, headers=None, binary=False):
        args = {"Accept": "application/json", "X-Tenant-Id": SITE}
        args.update(headers or {})
        if self.token:
            args["Authorization"] = "Bearer " + self.token
            csrf = next((c.value for c in self.cookies if c.name.endswith("_csrf")), None)
            if csrf:
                args["X-CSRF-Token"] = csrf
        if isinstance(payload, dict):
            args["Content-Type"] = "application/json"
            payload = json.dumps(payload).encode()
        req = Request(self.target + "/api" + route, data=payload, headers=args, method=method)
        for attempt in (1, 2):
            try:
                response = self.opener.open(req, timeout=12)
            except HTTPError as exc:
                response = exc
            except (OSError, URLError) as exc:
                raise Failure("http-transport") from exc
            with response:
                code = response.code
                retry_after = response.headers.get("Retry-After", "")
                if binary:
                    content_type = response.headers.get("Content-Type", "")
                    digest = response.headers.get("X-Content-SHA256", "")
                data = response.read(65537)
            check(len(data) <= 65536, "http-reply-limit")
            if binary and code == expected:
                self.evidence(self.stage, outcome="http-success", httpStatus=code)
                return data, content_type, digest
            try:
                result = json.loads(data)
            except ValueError:
                result = {}
            if code == expected:
                check(isinstance(result, dict), "http-json-shape")
                self.evidence(self.stage, outcome="http-success", httpStatus=code)
                return result
            detail = result.get("detail") if isinstance(result, dict) else None
            reason = detail if isinstance(detail, str) and detail in SAFE_HTTP_ERROR else "unclassified"
            # Both synthetic uploads use the same owner. The real API permits
            # one completed PUT per 60s and returns this 429 before admission.
            # Honor one bounded Retry-After for those exact original bytes.
            if (attempt == 1 and self.stage == "negative-quarantine" and method == "PUT"
                    and code == 429 and reason == "media_rate_limit_exceeded"
                    and re.fullmatch(r"[1-9][0-9]?", retry_after) and int(retry_after) <= 60):
                delay = int(retry_after)
                self.evidence(self.stage, outcome="waiting-for-rate-limit", httpStatus=code,
                              error=reason, retryAfterSeconds=delay)
                time.sleep(delay + 0.25)
                continue
            self.evidence(self.stage, outcome="http-unexpected", httpStatus=code, error=reason)
            print(f"::error::MediaInfo HTTP {self.stage}: status={code} error={reason}", file=sys.stderr)
            raise Failure("http-status")
        raise Failure("http-status")

    def verify_safe_preview(self, asset, source_sha, detail):
        self.stage = "positive-safe-preview"
        variants = detail.get("variants")
        check(detail.get("id") == asset and detail.get("status") == "ready"
              and detail.get("sha256") == source_sha and isinstance(variants, list),
              "http-promotion-mismatch")
        descriptors = [v for v in variants if isinstance(v, dict) and v.get("name") == "safe"]
        check(len(descriptors) == 1, "safe-preview-descriptor")
        safe = descriptors[0]
        size, sha = safe.get("byteSize"), safe.get("sha256")
        check(type(size) is int and 24 <= size <= 65536 and safe.get("mediaType") == "image/png"
              and safe.get("inlineSafe") is True and isinstance(sha, str)
              and re.fullmatch(r"[a-f0-9]{64}", sha) and sha != source_sha, "safe-preview-descriptor")
        content = self.http("GET", f"/content/v1/assets/{asset}", 200)
        grant = content.get("downloadGrant")
        check(content.get("id") == asset and content.get("sha256") == source_sha
              and content.get("status") == "ready" and isinstance(grant, str)
              and 32 <= len(grant) <= 4096 and grant.isascii()
              and all(33 <= ord(ch) <= 126 for ch in grant), "safe-preview-grant")
        blob, mime, digest = self.http(
            "GET", f"/media/v1/assets/{asset}/content", 200,
            headers={"Accept": "image/png", "Download-Grant": grant}, binary=True,
        )
        check(mime.split(";", 1)[0].strip().lower() == "image/png"
              and len(blob) == size and digest == sha and hashlib.sha256(blob).hexdigest() == sha
              and blob[:8] == b"\x89PNG\r\n\x1a\n" and blob[12:16] == b"IHDR"
              and int.from_bytes(blob[16:20], "big") == safe.get("width") == 640
              and int.from_bytes(blob[20:24], "big") == safe.get("height") == 160,
              "safe-preview-byte-binding")
        self.evidence(self.stage, outcome="safe-preview-verified", mediaType="image/png",
                      previewSha256=sha, previewByteSize=size, width=640, height=160)

    def login(self):
        self.stage = "auth"
        # Fixed disposable identities from workspace_fixture.seed; no account or secret from outside CI.
        result = self.http("POST", "/auth/login", 200, payload={
            "email": "workspace124-owner@example.test", "password": "SyntheticE2e124!Password",
        })
        token = result.get("access_token", "")
        check(isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_.-]{20,8192}", token), "auth-bearer-missing")
        self.token = token

    def upload(self, name, mime, data, role):
        self.stage = role + "-create"
        sha = hashlib.sha256(data).hexdigest()
        created = self.http("POST", "/media/v1/uploads", 201, payload={
            "filename": name, "media_type": mime, "byte_size": len(data), "sha256": sha,
        }, headers={"Idempotency-Key": "media-http-qualification-" + role})
        asset = created.get("id")
        grant = created.get("uploadGrant")
        check(isinstance(asset, str) and re.fullmatch(r"[a-f0-9-]{36}", asset)
              and isinstance(grant, str) and 32 <= len(grant) <= 4096, "upload-grant-shape")
        self.stage = role + "-quarantine"
        completed = self.http("PUT", f"/media/v1/assets/{asset}/content", 200, payload=data,
                              headers={"Content-Type": mime, "Upload-Grant": grant})
        check((completed.get("id"), completed.get("status"), completed.get("sha256")) ==
              (asset, "quarantined", sha), "upload-quarantine-binding")
        self.evidence(self.stage, outcome="byte-bound", sourceSha256=sha)
        return asset, sha

    def persisted(self, asset):
        query = """
START TRANSACTION READ ONLY;
SELECT json_build_object(
  'state', a.status, 'source', a.sha256, 'version', a.current_object_version,
  'objectSha', o.sha256, 'materializedVersion', o.id IS NOT NULL,
  'decision', i.decision, 'decoder', i.decoder_ref, 'measurements', i.measurements,
  'resultSha', i.result_sha256, 'jobError', j.error_code, 'jobState', j.status,
  'jobSource', j.request_digest, 'jobAttempt', j.attempt, 'jobMaxAttempts', j.maximum_attempts,
  'safeVariant', EXISTS (SELECT 1 FROM sitecontent_mediavariant v
    WHERE v.asset_id=a.id AND v.name='safe' AND v.source_sha256=a.sha256))
FROM sitecontent_mediaasset a
-- Rejected uploads never materialize an accepted object-version row.
LEFT JOIN sitecontent_mediaobjectversion o ON o.site_id=a.site_id AND o.asset_id=a.id
  AND o.version=a.current_object_version
LEFT JOIN LATERAL (SELECT * FROM sitecontent_mediainspectionresult pi
  WHERE pi.site_id=a.site_id AND pi.object_version_id=o.id ORDER BY pi.attempt DESC LIMIT 1) i ON true
LEFT JOIN sitecontent_mediajob j ON j.site_id=a.site_id AND j.asset_id=a.id
  AND j.kind='inspect'
  AND j.idempotency_key='inspect:' || a.id::text || ':' || a.current_object_version::text
WHERE a.site_id='base2-obsidian' AND a.id=:'asset';
ROLLBACK;
"""
        response = subprocess.run(
            self.compose + ["exec", "-T", "postgres", "psql", "-XqAt", "-U", "e2e", "-d", "e2e",
                            "-v", "ON_ERROR_STOP=1", "-v", f"asset={asset}"],
            input=query, capture_output=True, text=True, timeout=8, check=False,
        )
        check(not response.returncode and len(response.stdout) <= 8192, "durable-read")
        try:
            row = json.loads(response.stdout) if response.stdout.strip() else {}
        except ValueError as exc:
            raise Failure("durable-read-shape") from exc
        check(isinstance(row, dict), "durable-read-shape")
        return row

    def observe(self, role, asset, sha):
        self.stage = role + "-durable"
        started = time.monotonic()
        deadline = started + FIRST_RESULT_SECONDS
        row = {}
        last_trace = None
        retry_window_admitted = False
        while time.monotonic() < deadline:
            row = self.persisted(asset)
            state = safe_status(row.get("state"))
            if role == "positive" and state == "ready":
                check(row.get("source") == row.get("objectSha") == sha and row.get("version") == 1
                      and row.get("materializedVersion") is True and row.get("decision") == "accepted"
                      and row.get("decoder") == "mediainfo:26.10"
                      and row.get("safeVariant") is True and isinstance(row.get("resultSha"), str)
                      and re.fullmatch(r"[a-f0-9]{64}", row["resultSha"]), "accepted-receipt-mismatch")
                duration = (row.get("measurements") or {}).get("durationSeconds")
                check(type(duration) in (int, float) and abs(duration - 0.9) < 1e-6, "signed-duration-mismatch")
                self.evidence(self.stage, outcome="accepted", state=state, decoder="mediainfo:26.10",
                              durationSeconds=duration, resultSha256=row["resultSha"], sourceSha256=sha)
                return
            if role == "negative":
                if self.negative_terminal(row, state, sha):
                    self.evidence(self.stage, outcome="not-promoted", state=state, sourceSha256=sha,
                                  jobState="failed", error="media_decoder_failed",
                                  jobAttempt=row["jobAttempt"], jobMaxAttempts=row["jobMaxAttempts"])
                    return
                trace = self.durable_trace(row)
                if trace != last_trace:
                    self.evidence(self.stage, outcome="observed", **trace)
                    last_trace = trace
                if not retry_window_admitted and self.negative_retry_in_progress(row, state, sha):
                    deadline = started + NEGATIVE_RETRY_BUDGET_SECONDS
                    retry_window_admitted = True
                    self.evidence(self.stage, outcome="waiting-for-configured-retries", **trace)
            if state in {"failed", "rejected", "purged"} or row.get("jobState") == "cancelled":
                self.evidence(self.stage, outcome="unexpected-terminal-state", **self.durable_trace(row))
                raise Failure("unexpected-terminal-state")
            time.sleep(1.5)
        self.evidence(self.stage, outcome="timeout", **self.durable_trace(row))
        raise Failure("durable-result-timeout")

    @staticmethod
    def negative_terminal(row, state, sha):
        if not row:
            return False
        check(state not in {"ready", "accepted"} and row.get("decision") is None
              and row.get("materializedVersion") is False and row.get("safeVariant") is False,
              "malformed-upload-promoted")
        check(row.get("source") == sha and row.get("version") == 1, "malformed-negative-source-mismatch")
        if row.get("jobError") != "media_decoder_failed" or row.get("jobState") != "failed":
            return False
        check(state == "failed" and row.get("jobSource") == sha and row.get("objectSha") is None
              and row.get("jobAttempt") == row.get("jobMaxAttempts") == 3,
              "malformed-negative-job-mismatch")
        return True

    @staticmethod
    def negative_retry_in_progress(row, state, sha):
        return (state == "quarantined" and row.get("jobSource") == sha
                and row.get("jobError") == "media_decoder_failed"
                and row.get("jobState") in {"retryable", "running"} and row.get("jobMaxAttempts") == 3
                and type(row.get("jobAttempt")) is int and 1 <= row["jobAttempt"] <= 3)

    @staticmethod
    def durable_trace(row):
        job, error = row.get("jobState"), row.get("jobError")
        attempt, maximum = row.get("jobAttempt"), row.get("jobMaxAttempts")
        return {"state": safe_status(row.get("state")), "assetFound": bool(row),
                "jobState": job if job in VALID_JOB_STATE else "unknown",
                "workerError": error if error in SAFE_DURABLE_ERROR else "unclassified",
                "jobAttempt": attempt if type(attempt) is int and 0 <= attempt <= 3 else None,
                "jobMaxAttempts": maximum if type(maximum) is int and 1 <= maximum <= 3 else None}


def sanitize_compose():
    data = sys.stdin.read(32769)
    check(len(data) <= 32768, "compose-state-limit")
    if not data.strip():
        rows = []
    elif data.lstrip().startswith("["):
        rows = json.loads(data)
    else:
        rows = [json.loads(line) for line in data.splitlines() if line]
    emitted = []
    for row in rows:
        service = row.get("Service")
        if service not in {"postgres", "redis", "workspace-db-role", "api-migrate", "django-migrate",
                           "workspace-fixture", "media-inspector", "media-inspector-spool-init",
                           "api", "celery-content-worker", "celery-beat"}:
            continue
        emitted.append({"service": service,
                        "state": row.get("State") if row.get("State") in
                            {"created", "running", "exited", "dead", "restarting"} else "unknown",
                        "health": row.get("Health") if row.get("Health") in
                            {"starting", "healthy", "unhealthy", ""} else "unknown",
                        "exitCode": row.get("ExitCode") if type(row.get("ExitCode")) is int else None})
    print(json.dumps(emitted, sort_keys=True))


def main():
    if sys.argv[1:] == ["sanitize-compose"]:
        sanitize_compose()
        return 0
    _, mode, repo_value, project, port, image, source, log = sys.argv
    check(mode == "exercise" and re.fullmatch(r"base2-media-http-[0-9]+-[0-9]+", project)
          and port.isdecimal() and 1024 <= int(port) <= 65535
          and re.fullmatch(r"sha256:[a-f0-9]{64}", image)
          and re.fullmatch(r"[a-f0-9]{40}", source), "runtime-identity")
    repo = Path(repo_value)
    compose = ["docker", "compose", "-p", project, "-f", str(repo / "e2e/docker-compose.e2e.yml"),
               "-f", str(repo / "e2e/docker-compose.mediainfo-http.yml")]
    proof = Proof("http://127.0.0.1:" + str(int(port)), source, image, Path(log), compose)
    try:
        proof.stage = "fixture-pins"
        positive = media_bytes(repo / FILE_ROOT / POS_FILE, 8784)
        check(hashlib.sha256(positive).hexdigest() == POS_SHA, "positive-fixture-digest")
        negative = media_bytes(repo / FILE_ROOT / NEG_FILE, 80)
        blob = b"blob " + str(len(negative)).encode("ascii") + b"\0" + negative
        check(hashlib.sha1(blob, usedforsecurity=False).hexdigest() == NEG_BLOB, "negative-fixture-blob")
        proof.login()
        positive_asset, positive_sha = proof.upload("qualification.ogg", "audio/ogg", positive, "positive")
        proof.observe("positive", positive_asset, positive_sha)
        proof.stage = "positive-http-detail"
        detail = proof.http("GET", f"/media/v1/assets/{positive_asset}", 200)
        proof.verify_safe_preview(positive_asset, positive_sha, detail)
        proof.observe("negative", *proof.upload("qualification-malformed.mp3", "audio/mpeg", negative, "negative"))
        proof.evidence("complete", outcome="passed")
        return 0
    except (Failure, subprocess.TimeoutExpired, OSError, TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, Failure) else "local-execution"
        proof.evidence(proof.stage, outcome="failed", error=reason)
        print(f"::error::MediaInfo HTTP {proof.stage}: {reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

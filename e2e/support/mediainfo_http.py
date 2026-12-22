"""Loopback HTTP and durable worker proof; no production credentials or fixture-ready rows."""
from __future__ import annotations

import hashlib
import http.cookiejar
from http.client import RemoteDisconnected
import json
import os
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
MP4_ROOT = "api/experiments/mediainfo/fixtures"
MP4_FILE = "rot90-synthetic.mp4"
MP4_SHA = "41a5dfdcd8e16d71c89fc78e03a6c00344018ce980bf62b98e56635db9bc7c21"
MAXIMUM_BYTES = 25 * 1024 * 1024
# Same finite free-atom padding and digests as media_inspector_container_acceptance.
# This proves full transport size, not a 25 MiB encoded video.
MP4_BOUNDARY = (
    ("boundary-below", MAXIMUM_BYTES - 1, "7af5736b52306d6d4b823cfc7300a953e37a55faec72550a3f1c43101fb7c0e8"),
    ("boundary-at", MAXIMUM_BYTES, "eb4724089f6326f55f5dc6c0a593ac97b50afd5cfede37b76b03a025b6fa5d08"),
)
BOUNDARY_ROLES = {row[0] for row in MP4_BOUNDARY}
RETRY_PUT_STAGES = {"negative-quarantine"} | {role + "-quarantine" for role in BOUNDARY_ROLES}
OVERLIMIT_KEY = "media-http-qualification-boundary-over"
# Mirror the existing per-principal fixed-window completion policy; verify
# against the exact running API before any large-body boundary request.
BOUNDARY_RATE_WINDOW_MS = 60000
BOUNDARY_RATE_MARGIN_MS = 250
BOUNDARY_MAX_ELAPSED_MS = 660000  # existing 11-minute companion deadline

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
    "media_scanner_response_invalid", "media_scanner_identity_changed",
}
SAFE_HTTP_ERROR = {
    "media_upload_capacity_exhausted", "media_dependency_unavailable",
    "media_integrity_failed", "media_policy_rejected", "media_upload_timeout",
    "media_rate_limit_exceeded", "media_rate_limit_unavailable", "media_not_found",
    "media_upload_grant_invalid", "media_media_signature_invalid", "media_quota_object_exceeded",
}


class Failure(Exception):
    pass


def transport_failure_kind(exc):
    # Do not retain exception text, URL, request/response headers or body.
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, RemoteDisconnected)):
        return "peer-closed-before-response"
    if isinstance(reason, TimeoutError):
        return "timeout-before-response"
    if isinstance(reason, ConnectionRefusedError):
        return "connection-refused"
    return "other-transport"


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


def boundary_mp4(source, size, expected_sha):
    check(len(source) == 1793 and hashlib.sha256(source).hexdigest() == MP4_SHA
          and any((size, expected_sha) == (row[1], row[2]) for row in MP4_BOUNDARY),
          "boundary-fixture-identity")
    atom_size = size - len(source)
    content = source + atom_size.to_bytes(4, "big") + b"free" + bytes(atom_size - 8)
    check(len(content) == size and hashlib.sha256(content).hexdigest() == expected_sha,
          "boundary-fixture-digest")
    return content


class Proof:
    def __init__(self, target, source, image, log, compose):
        self.target, self.source, self.image, self.log, self.compose = target, source, image, log, compose
        self.cookies = http.cookiejar.CookieJar()
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(self.cookies))
        self.token = None
        self.stage = "initialization"
        # The companion process is invoked only after the legacy suite exits.
        # Its start is a conservative reference for unknown legacy final PUT
        # timing, not an invented prior admission receipt.
        self._boundary_anchor = (*self.boundary_clock(), "companion-start")

    def evidence(self, stage, **safe_fields):
        with self.log.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"schemaVersion": 1, "sourceCommit": self.source,
                                  "imageId": self.image, "stage": stage, **safe_fields}, sort_keys=True) + "\n")


    @staticmethod
    def boundary_clock():
        return time.monotonic_ns(), time.time_ns()

    @staticmethod
    def boundary_pause(seconds):
        time.sleep(seconds)

    def boundary_rate_policy(self):
        self.stage = "boundary-rate-policy"
        # Inspect the effective fixed-window tuple inside the exact running API;
        # no scope keys, tenant values, environment or Redis records are exported.
        response = subprocess.run(
            self.compose + ["exec", "-T", "api", "python", "-c",
                            "import json; from api.security.rate_limit import _limit_for_scope; "
                            "print(json.dumps(_limit_for_scope('media_upload_complete')))"],
            capture_output=True, text=True, timeout=8, check=False,
        )
        check(response.returncode == 0 and len(response.stdout) <= 128, "boundary-rate-policy-unverified")
        try:
            policy = json.loads(response.stdout)
        except ValueError as exc:
            raise Failure("boundary-rate-policy-unverified") from exc
        check(type(policy) is list and len(policy) == 2 and all(type(v) is int for v in policy)
              and policy == [BOUNDARY_RATE_WINDOW_MS, 1], "boundary-rate-policy-unverified")
        self.evidence(self.stage, outcome="verified", windowMs=BOUNDARY_RATE_WINDOW_MS, maximumRequests=1)

    def pace_boundary_upload(self, role):
        self.stage = role + "-rate-window"
        expected_anchor = "companion-start" if role == "boundary-below" else "boundary-below-quarantine"
        anchor_mono, anchor_wall, anchor_role = self._boundary_anchor
        check(role in BOUNDARY_ROLES and anchor_role == expected_anchor, "boundary-rate-window-anchor")
        now_mono, _now_wall = self.boundary_clock()
        elapsed_before = now_mono - anchor_mono
        check(elapsed_before >= 0, "boundary-rate-window-clock")
        minimum_ns = BOUNDARY_RATE_WINDOW_MS * 1_000_000
        target_ns = (BOUNDARY_RATE_WINDOW_MS + BOUNDARY_RATE_MARGIN_MS) * 1_000_000
        wait_ns = max(0, target_ns - elapsed_before)
        if wait_ns:
            self.boundary_pause(wait_ns / 1_000_000_000)
        finished_mono, finished_wall = self.boundary_clock()
        elapsed_mono = finished_mono - anchor_mono
        elapsed_wall = finished_wall - anchor_wall
        # Both clocks must advance by the unmodified window; fail closed on a
        # wall clock rollback or interrupted sleep, before creating another grant.
        check(minimum_ns <= elapsed_mono <= BOUNDARY_MAX_ELAPSED_MS * 1_000_000
              and minimum_ns <= elapsed_wall <= BOUNDARY_MAX_ELAPSED_MS * 1_000_000,
              "boundary-rate-window-clock")
        self.evidence(self.stage, outcome="paced", reference=anchor_role,
                      windowMs=BOUNDARY_RATE_WINDOW_MS,
                      elapsedMonotonicMs=elapsed_mono // 1_000_000,
                      elapsedWallMs=elapsed_wall // 1_000_000,
                      waitMs=(wait_ns + 999_999) // 1_000_000)

    def http(self, method, route, expected, *, payload=None, headers=None, binary=False, declaration_rejection=False):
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
            started = time.monotonic()
            try:
                response = self.opener.open(req, timeout=12)
            except HTTPError as exc:
                response = exc
            except (OSError, URLError) as exc:
                self.evidence(self.stage, outcome="transport-failed", error="http-transport",
                              transportFailure=transport_failure_kind(exc), requestAttempt=attempt,
                              elapsedMs=int((time.monotonic() - started) * 1000))
                # No response was observed: never assume 429 or replay this PUT.
                raise Failure("http-transport") from exc
            with response:
                code = response.code
                retry_after = response.headers.get("Retry-After", "")
                if declaration_rejection:
                    cache = response.headers.get("Cache-Control", "")
                    grant_header = response.headers.get("Upload-Grant")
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
                if declaration_rejection:
                    check(method == "POST" and route == "/media/v1/uploads" and expected == 422
                          and result == {"detail": "media_quota_object_exceeded"}
                          and grant_header is None and cache == "private, no-store",
                          "boundary-overlimit-response")
                self.evidence(self.stage, outcome="http-success", httpStatus=code)
                return result
            detail = result.get("detail") if isinstance(result, dict) else None
            reason = detail if isinstance(detail, str) and detail in SAFE_HTTP_ERROR else "unclassified"
            # Both synthetic uploads use the same owner. The real API permits
            # one completed PUT per 60s and returns this 429 before admission.
            # Honor one bounded Retry-After for those exact original bytes.
            if (attempt == 1 and self.stage in RETRY_PUT_STAGES and method == "PUT"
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

    def verify_safe_preview(self, asset, source_sha, detail, *, role="positive", height=160):
        self.stage = role + "-safe-preview"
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
              and int.from_bytes(blob[20:24], "big") == safe.get("height") == height,
              "safe-preview-byte-binding")
        self.evidence(self.stage, outcome="safe-preview-verified", mediaType="image/png",
                      previewSha256=sha, previewByteSize=size, width=640, height=height)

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
        size_evidence = {"byteSize": len(data)} if role in BOUNDARY_ROLES else {}
        self.evidence(self.stage, outcome="byte-bound", sourceSha256=sha, **size_evidence)
        if role in BOUNDARY_ROLES:
            # Anchor only after a real successful quarantine and digest binding.
            self._boundary_anchor = (*self.boundary_clock(), role + "-quarantine")
        return asset, sha

    def persisted(self, asset):
        query = """
START TRANSACTION READ ONLY;
SELECT json_build_object(
  'state', a.status, 'source', a.sha256, 'version', a.current_object_version,
  'objectSha', o.sha256, 'materializedVersion', o.id IS NOT NULL,
  'objectBytes', o.byte_size, 'detectedType', o.detected_type, 'objectScanner', o.scanner_ref,
  'inspectionType', i.observed_media_type, 'scanner', i.scanner_ref,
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

    def declaration_session_count(self):
        # Read only an exact synthetic key; never export account IDs or session tokens.
        query = """
START TRANSACTION READ ONLY;
SELECT count(*) FROM sitecontent_mediauploadsession
WHERE site_id='base2-obsidian' AND idempotency_key=:'key';
ROLLBACK;
"""
        response = subprocess.run(
            self.compose + ["exec", "-T", "postgres", "psql", "-XqAt", "-U", "e2e", "-d", "e2e",
                            "-v", "ON_ERROR_STOP=1", "-v", f"key={OVERLIMIT_KEY}"],
            input=query, capture_output=True, text=True, timeout=8, check=False,
        )
        check(response.returncode == 0 and response.stdout.strip() == "0", "boundary-overlimit-session")

    def reject_boundary_declaration(self):
        self.stage = "boundary-over-declaration"
        check(bool(self.token), "boundary-auth-missing")
        self.declaration_session_count()
        self.http("POST", "/media/v1/uploads", 422, payload={
            "filename": "boundary-over-declaration.mp4", "media_type": "video/mp4",
            "byte_size": MAXIMUM_BYTES + 1, "sha256": "a" * 64,
        }, headers={"Idempotency-Key": OVERLIMIT_KEY}, declaration_rejection=True)
        self.declaration_session_count()
        self.evidence(self.stage, outcome="declaration-rejected", byteSize=MAXIMUM_BYTES + 1,
                      httpStatus=422, error="media_quota_object_exceeded", grantSessionCreated=False)

    def observe_boundary(self, role, asset, sha, size, definition_version):
        self.stage = role + "-durable"
        check(any((role, size, sha) == row for row in MP4_BOUNDARY), "boundary-case-identity")
        started = time.monotonic()
        deadline = started + FIRST_RESULT_SECONDS
        row = {}
        expected_scanner = "clamav:1.5.5-" + definition_version
        while time.monotonic() < deadline:
            row = self.persisted(asset)
            state = safe_status(row.get("state"))
            if state == "ready":
                check(row.get("source") == row.get("objectSha") == sha
                      and row.get("version") == 1 and row.get("materializedVersion") is True
                      and row.get("decision") == "accepted" and row.get("decoder") == "mediainfo:26.10"
                      and row.get("detectedType") == row.get("inspectionType") == "video/mp4"
                      and row.get("scanner") == row.get("objectScanner") == expected_scanner
                      and type(row.get("objectBytes")) is int and row.get("objectBytes") == size
                      and row.get("safeVariant") is True and isinstance(row.get("resultSha"), str)
                      and re.fullmatch(r"[a-f0-9]{64}", row["resultSha"]),
                      "boundary-accepted-receipt-mismatch")
                # The persisted result digest comes from the runtime client's verified worker receipt.
                # The legacy proof does not pin a duration for this rotated fixture; do not invent one.
                self.evidence(self.stage, outcome="accepted", state=state, decoder="mediainfo:26.10",
                              scanner=expected_scanner, byteSize=size, sourceSha256=sha,
                              resultSha256=row["resultSha"],
                              elapsedMs=int((time.monotonic() - started) * 1000))
                return
            if state in {"failed", "rejected", "purged"} or row.get("jobState") == "cancelled":
                self.evidence(self.stage, outcome="unexpected-terminal-state",
                              elapsedMs=int((time.monotonic() - started) * 1000), **self.durable_trace(row))
                raise Failure("boundary-unexpected-terminal-state")
            time.sleep(1.5)
        self.evidence(self.stage, outcome="timeout",
                      elapsedMs=int((time.monotonic() - started) * 1000), **self.durable_trace(row))
        raise Failure("boundary-durable-result-timeout")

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


def verify_boundary_evidence(path, source, image, definition_version, receipt):
    # The launcher independently validates the retained, bounded output from
    # its mandatory companion before it can report success. This projection
    # does not grant release credit or replace the actual HTTP/native run.
    check(re.fullmatch(r"[a-f0-9]{40}", source)
          and re.fullmatch(r"sha256:[a-f0-9]{64}", image)
          and re.fullmatch(r"[1-9][0-9]{0,11}", definition_version), "boundary-evidence-identity")
    check(path.is_file() and not path.is_symlink(), "boundary-evidence-missing")
    with path.open("rb") as stream:
        data = stream.read(65537)
    check(0 < len(data) <= 65536 and data.endswith(b"\n"), "boundary-evidence-size")

    def strict_object(pairs):
        result = {}
        for key, value in pairs:
            check(key not in result, "boundary-evidence-duplicate-key")
            result[key] = value
        return result

    rows = [json.loads(line, object_pairs_hook=strict_object) for line in data.splitlines()]
    check(0 < len(rows) <= 64 and all(
        isinstance(row, dict) and type(row.get("schemaVersion")) is int and row["schemaVersion"] == 1
        and row.get("sourceCommit") == source and row.get("imageId") == image
        and row.get("outcome") not in {"failed", "timeout", "http-unexpected", "unexpected-terminal-state", "transport-failed"}
        for row in rows), "boundary-evidence-row-identity")
    def matching(stage, outcome):
        return [row for row in rows if row.get("stage") == stage and row.get("outcome") == outcome]

    allowed = {("auth", "http-success"), ("boundary-rate-policy", "verified"),
               ("boundary-over-declaration", "http-success"),
               ("boundary-over-declaration", "declaration-rejected"), ("boundary-complete", "passed")}
    for role in BOUNDARY_ROLES:
        allowed.update({
            (role + "-rate-window", "paced"),
            (role + "-create", "http-success"), (role + "-quarantine", "http-success"),
            (role + "-quarantine", "byte-bound"), (role + "-quarantine", "waiting-for-rate-limit"),
            (role + "-durable", "accepted"), (role + "-http-detail", "http-success"),
            (role + "-safe-preview", "http-success"), (role + "-safe-preview", "safe-preview-verified"),
            (role + "-complete", "passed"),
        })
    check(all(isinstance(row.get("stage"), str) and isinstance(row.get("outcome"), str)
              and (row["stage"], row["outcome"]) in allowed for row in rows), "boundary-evidence-unexpected-row")
    for role in BOUNDARY_ROLES:
        waits=matching(role + "-quarantine", "waiting-for-rate-limit")
        check(len(waits) <= 1 and all(row.get("httpStatus") == 429
                  and row.get("error") == "media_rate_limit_exceeded"
                  and type(row.get("retryAfterSeconds")) is int and 1 <= row["retryAfterSeconds"] <= 60
                  for row in waits), "boundary-evidence-retry")

    def one(stage, outcome):
        found = matching(stage, outcome)
        check(len(found) == 1, "boundary-evidence-inventory")
        return found[0]

    def http_success(stage, status, count=1):
        found = matching(stage, "http-success")
        check(len(found) == count and all(type(row.get("httpStatus")) is int and row["httpStatus"] == status
                                          for row in found), "boundary-evidence-http")

    def elapsed(row):
        return type(row.get("elapsedMs")) is int and 0 <= row["elapsedMs"] <= 660000

    policy = one("boundary-rate-policy", "verified")
    check(type(policy.get("windowMs")) is int and policy["windowMs"] == BOUNDARY_RATE_WINDOW_MS
          and type(policy.get("maximumRequests")) is int and policy["maximumRequests"] == 1,
          "boundary-evidence-rate-policy")
    http_success("auth", 200)
    auth = one("auth", "http-success")
    check(rows.index(policy) < rows.index(auth), "boundary-evidence-rate-policy-order")
    previous_complete = None
    expected_scanner = "clamav:1.5.5-" + definition_version
    for role, size, sha in MP4_BOUNDARY:
        paced = one(role + "-rate-window", "paced")
        expected_anchor = "companion-start" if role == "boundary-below" else "boundary-below-quarantine"
        check(paced.get("reference") == expected_anchor
              and type(paced.get("windowMs")) is int and paced["windowMs"] == BOUNDARY_RATE_WINDOW_MS
              and all(type(paced.get(field)) is int
                      and BOUNDARY_RATE_WINDOW_MS <= paced[field] <= BOUNDARY_MAX_ELAPSED_MS
                      for field in ("elapsedMonotonicMs", "elapsedWallMs"))
              and type(paced.get("waitMs")) is int
              and 0 <= paced["waitMs"] <= BOUNDARY_RATE_WINDOW_MS + BOUNDARY_RATE_MARGIN_MS,
              "boundary-evidence-rate-window")
        create = one(role + "-create", "http-success")
        check(rows.index(previous_complete or auth) < rows.index(paced) < rows.index(create),
              "boundary-evidence-rate-window-order")
        http_success(role + "-create", 201)
        http_success(role + "-quarantine", 200)
        quarantine = one(role + "-quarantine", "http-success")
        bound = one(role + "-quarantine", "byte-bound")
        check(rows.index(create) < rows.index(quarantine) < rows.index(bound),
              "boundary-evidence-quarantine-order")
        check(bound.get("byteSize") == size and bound.get("sourceSha256") == sha,
              "boundary-evidence-quarantine")
        accepted = one(role + "-durable", "accepted")
        result_sha = accepted.get("resultSha256")
        check(accepted.get("byteSize") == size and accepted.get("sourceSha256") == sha
              and accepted.get("state") == "ready" and accepted.get("decoder") == "mediainfo:26.10"
              and accepted.get("scanner") == expected_scanner and isinstance(result_sha, str)
              and re.fullmatch(r"[a-f0-9]{64}", result_sha) and elapsed(accepted), "boundary-evidence-durable")
        http_success(role + "-http-detail", 200)
        http_success(role + "-safe-preview", 200, 2)
        preview = one(role + "-safe-preview", "safe-preview-verified")
        check(preview.get("mediaType") == "image/png" and preview.get("width") == 640
              and preview.get("height") == 360 and type(preview.get("previewByteSize")) is int
              and 24 <= preview["previewByteSize"] <= 65536
              and isinstance(preview.get("previewSha256"), str)
              and re.fullmatch(r"[a-f0-9]{64}", preview["previewSha256"])
              and preview["previewSha256"] != sha, "boundary-evidence-preview")
        completion=one(role + "-complete", "passed")
        check(completion.get("byteSize") == size and elapsed(completion), "boundary-evidence-completion")
        check(rows.index(bound) < rows.index(accepted) < rows.index(preview) < rows.index(completion),
              "boundary-evidence-completion-order")
        previous_complete = completion
    http_success("boundary-over-declaration", 422)
    refused=one("boundary-over-declaration", "declaration-rejected")
    check(rows.index(previous_complete) < rows.index(one("boundary-over-declaration", "http-success"))
          < rows.index(refused), "boundary-evidence-declaration-order")
    check(refused.get("byteSize") == MAXIMUM_BYTES + 1 and refused.get("httpStatus") == 422
          and refused.get("error") == "media_quota_object_exceeded"
          and refused.get("grantSessionCreated") is False, "boundary-evidence-declaration")
    complete=one("boundary-complete", "passed")
    check(rows[-1] is complete and complete.get("qualification") == "http-size-boundary",
          "boundary-evidence-terminal")
    value = {"schemaVersion": 1, "proofKind": "runtime_evidence_projection",
             "sourceCommit": source, "imageId": image, "definitionVersion": definition_version,
             "stage": "full-size-http-boundary-evidence", "status": "passed",
             "cases": 2, "overlimitDeclarationRejected": True,
             "logSha256": hashlib.sha256(data).hexdigest()}
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.write("\n")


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
    if sys.argv[1:2] == ["verify-boundary-evidence"]:
        try:
            check(len(sys.argv) == 7, "boundary-evidence-arguments")
            _, _, log, source, image, version, receipt = sys.argv
            verify_boundary_evidence(Path(log), source, image, version, Path(receipt))
        except (Failure, OSError, TypeError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, Failure) else "boundary-evidence-local-execution"
            print(f"::error::MediaInfo HTTP boundary evidence: {reason}", file=sys.stderr)
            return 1
        return 0
    if sys.argv[1:] == ["sanitize-compose"]:
        sanitize_compose()
        return 0
    _, mode, repo_value, project, port, image, source, log = sys.argv
    check(mode in {"exercise", "exercise-boundary"} and re.fullmatch(r"base2-media-http-[0-9]+-[0-9]+", project)
          and port.isdecimal() and 1024 <= int(port) <= 65535
          and re.fullmatch(r"sha256:[a-f0-9]{64}", image)
          and re.fullmatch(r"[a-f0-9]{40}", source), "runtime-identity")
    repo = Path(repo_value)
    compose = ["docker", "compose", "-p", project, "-f", str(repo / "e2e/docker-compose.e2e.yml"),
               "-f", str(repo / "e2e/docker-compose.mediainfo-http.yml")]
    proof = Proof("http://127.0.0.1:" + str(int(port)), source, image, Path(log), compose)
    try:
        proof.stage = "fixture-pins"
        if mode == "exercise-boundary":
            # Companion invocation on the same exact running Compose spine. This is
            # deliberately not silently appended to the existing 16-minute CI lane.
            definition_version = os.environ.get("BASE2_MEDIA_HTTP_DEFINITIONS_VERSION", "")
            check(re.fullmatch(r"[1-9][0-9]{0,11}", definition_version),
                  "boundary-definition-version")
            source_mp4 = media_bytes(repo / MP4_ROOT / MP4_FILE, 1793)
            proof.boundary_rate_policy()
            proof.login()
            for role, size, expected_sha in MP4_BOUNDARY:
                # First wait is bounded by one window from companion start; the
                # second fills only the remainder since the prior verified PUT.
                # Never add a full minute atop its already-completed durable wait.
                proof.pace_boundary_upload(role)
                proof.stage = role + "-fixture"
                data = boundary_mp4(source_mp4, size, expected_sha)
                started = time.monotonic()
                try:
                    asset, sha = proof.upload(role + ".mp4", "video/mp4", data, role)
                finally:
                    del data
                proof.observe_boundary(role, asset, sha, size, definition_version)
                proof.stage = role + "-http-detail"
                detail = proof.http("GET", f"/media/v1/assets/{asset}", 200)
                proof.verify_safe_preview(asset, sha, detail, role=role, height=360)
                proof.evidence(role + "-complete", outcome="passed", byteSize=size,
                               elapsedMs=int((time.monotonic() - started) * 1000))
            proof.reject_boundary_declaration()
            proof.evidence("boundary-complete", outcome="passed", qualification="http-size-boundary")
            return 0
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

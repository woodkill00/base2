"""Offline HTTP companion proof contract. Real local transport, synthetic DB rows."""
import contextlib
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from urllib.error import URLError
from unittest.mock import patch
import zlib

import mediainfo_http as proof

SOURCE = Path(__file__).resolve().parents[2] / proof.MP4_ROOT / proof.MP4_FILE
VERSION = "27999"
ASSET = "00000000-0000-4000-8000-00000000000"
TOKEN = "synthetic.test.bearer.0123456789"
GRANT = "x" * 64

def png():
    def chunk(kind, data):
        value = kind + data
        return struct.pack(">I", len(data)) + value + struct.pack(">I", zlib.crc32(value))
    width, height = 640, 360
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" * (width * 3 + 1)) * height)) + chunk(b"IEND", b""))

def row_for(size, sha):
    return {
        "state": "ready", "source": sha, "objectSha": sha, "version": 1,
        "materializedVersion": True, "decision": "accepted", "decoder": "mediainfo:26.10",
        "detectedType": "video/mp4", "inspectionType": "video/mp4",
        "scanner": "clamav:1.5.5-" + VERSION, "objectScanner": "clamav:1.5.5-" + VERSION,
        "objectBytes": size, "safeVariant": True, "resultSha": "f" * 64,
    }

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.tmp)
        self.log = self.path / "http.jsonl"

    def test_pinned_mp4s(self):
        source = SOURCE.read_bytes()
        for role, size, sha in proof.MP4_BOUNDARY:
            with self.subTest(role=role):
                data = proof.boundary_mp4(source, size, sha)
                self.assertEqual(hashlib.sha256(data).hexdigest(), sha)
                self.assertEqual(len(data), size)
                self.assertEqual(int.from_bytes(data[len(source):len(source) + 4], "big"), size - len(source))
                self.assertEqual(data[len(source) + 4:len(source) + 8], b"free")
        with self.assertRaises(proof.Failure):
            proof.boundary_mp4(bytes(1793), proof.MAXIMUM_BYTES, proof.MP4_BOUNDARY[1][2])
        with self.assertRaises(proof.Failure):
            proof.boundary_mp4(source, proof.MAXIMUM_BYTES + 1, proof.MP4_BOUNDARY[1][2])

    def test_boundary_persistence_fail_closed(self):
        role, size, sha = proof.MP4_BOUNDARY[0]
        instance = proof.Proof("http://127.0.0.1:1", "a"*40, "sha256:"+"b"*64, self.log, [])
        for key, bad in [
            ("state", "failed"), ("source", "e"*64), ("objectSha", "e"*64), ("version", 2),
            ("materializedVersion", False), ("decision", "rejected"), ("decoder", "ffmpeg:9.1"),
            ("detectedType", "video/webm"), ("inspectionType", "video/webm"), ("scanner", "clamav:1.5.5-1"),
            ("objectScanner", "clamav:1.5.5-1"), ("objectBytes", size+1), ("safeVariant", False),
            ("resultSha", "not-a-digest"),
        ]:
            with self.subTest(key=key):
                with patch.object(instance, "persisted", return_value={**row_for(size, sha), key: bad}):
                    with self.assertRaises(proof.Failure):
                        instance.observe_boundary(role, ASSET+"1", sha, size, VERSION)
        with patch.object(instance, "persisted", return_value=row_for(size, sha)):
            instance.observe_boundary(role, ASSET+"1", sha, size, VERSION)
        record = json.loads(self.log.read_text().splitlines()[-1])
        self.assertEqual(record["byteSize"], size)
        self.assertEqual(record["outcome"], "accepted")

    def test_full_companion_entrypoint_local_transport(self):
        cases = {}
        observed = []
        errors = []
        preview = png()
        preview_sha = hashlib.sha256(preview).hexdigest()
        test = self
        # Simulate the same fixed-window/principal policy, including an unknown
        # final legacy PUT already charged to the first minute. Real socket
        # bodies still carry both pinned 25 MiB fixtures.
        clock_ns = [20_000_000_000]
        bucket_counts = {0: 1}
        rejected = []
        def boundary_clock():
            return clock_ns[0], 1_800_000_000_000_000_000 + clock_ns[0]
        def boundary_pause(seconds):
            clock_ns[0] += round(seconds * 1_000_000_000)

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, result, mime="application/json", extra=None):
                body = json.dumps(result).encode() if mime == "application/json" else result
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                try:
                    data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if self.path == "/api/auth/login":
                        self.reply(200, {"access_token": TOKEN})
                        return
                    test.assertEqual(self.headers["Authorization"], "Bearer "+TOKEN)
                    test.assertEqual(self.path, "/api/media/v1/uploads")
                    test.assertEqual(self.headers["X-Tenant-Id"], proof.SITE)
                    key = self.headers["Idempotency-Key"]
                    if key == proof.OVERLIMIT_KEY:
                        test.assertEqual(data["byte_size"], proof.MAXIMUM_BYTES+1)
                        self.reply(422, {"detail":"media_quota_object_exceeded"},
                                   extra={"Cache-Control":"private, no-store"})
                        observed.append(("declaration", data["byte_size"]))
                        return
                    role, size, sha = next(row for row in proof.MP4_BOUNDARY if key.endswith(row[0]))
                    test.assertEqual((data["byte_size"],data["sha256"],data["media_type"]),(size,sha,"video/mp4"))
                    asset = ASSET+str(len(cases)+1)
                    cases[asset] = (role,size,sha)
                    self.reply(201, {"id":asset,"uploadGrant":GRANT})
                except Exception as exc:
                    errors.append(exc)
                    self.reply(500, {})

            def do_PUT(self):
                try:
                    test.assertEqual(self.headers["Authorization"], "Bearer "+TOKEN)
                    test.assertEqual(self.headers["Upload-Grant"], GRANT)
                    asset = self.path.split("/")[-2]
                    role,size,sha = cases[asset]
                    test.assertEqual(int(self.headers["Content-Length"]),size)
                    bucket = clock_ns[0] // (proof.BOUNDARY_RATE_WINDOW_MS * 1_000_000)
                    bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1
                    if bucket_counts[bucket] > 1:
                        rejected.append((role, bucket))
                        self.reply(429, {"detail":"media_rate_limit_exceeded"}, extra={"Retry-After":"60"})
                        return  # early rejection: never read the real 25 MiB body
                    # Hash the real socket bytes without holding another 25 MiB copy.
                    left = size; digest = hashlib.sha256()
                    while left:
                        block=self.rfile.read(min(left,65536))
                        test.assertTrue(block)
                        digest.update(block);left -= len(block)
                    test.assertEqual(digest.hexdigest(),sha)
                    observed.append((role,size,sha))
                    self.reply(200, {"id":asset,"status":"quarantined","sha256":sha})
                except Exception as exc:
                    errors.append(exc)
                    self.reply(500, {})

            def do_GET(self):
                try:
                    test.assertEqual(self.headers["Authorization"], "Bearer "+TOKEN)
                    asset = self.path.split("/")[-2] if self.path.endswith("/content") else self.path.split("/")[-1]
                    role,size,sha = cases[asset]
                    if self.path.endswith("/content"):
                        test.assertEqual(self.headers["Download-Grant"], GRANT)
                        self.reply(200, preview, mime="image/png", extra={"X-Content-SHA256":preview_sha})
                    elif self.path.startswith("/api/content/"):
                        self.reply(200, {"id":asset,"sha256":sha,"status":"ready","downloadGrant":GRANT})
                    else:
                        self.reply(200, {"id":asset,"sha256":sha,"status":"ready","variants":[{
                            "name":"safe","byteSize":len(preview),"sha256":preview_sha,"mediaType":"image/png",
                            "inlineSafe":True,"width":640,"height":360,
                        }]})
                except Exception as exc:
                    errors.append(exc)
                    self.reply(500, {})

        with http.server.ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def fake_persisted(_self, asset):
                    role,size,sha=cases[asset]
                    test.assertIn((role,size,sha),observed)
                    return row_for(size,sha)
                argv = ["mediainfo_http.py","exercise-boundary",str(SOURCE.parents[4]),
                        "base2-media-http-1-1",str(server.server_port),"sha256:"+"b"*64,"a"*40,str(self.log)]
                with patch.object(proof.sys,"argv",argv), patch.dict(os.environ,{"BASE2_MEDIA_HTTP_DEFINITIONS_VERSION":VERSION}), \
                     patch.object(proof.Proof,"persisted",fake_persisted), \
                     patch.object(proof.Proof,"boundary_clock",side_effect=boundary_clock), \
                     patch.object(proof.Proof,"boundary_pause",side_effect=boundary_pause) as paced, \
                     patch.object(proof.subprocess,"run",return_value=proof.subprocess.CompletedProcess([],0,"[60000, 1]\n","")), \
                     patch.object(proof.Proof,"declaration_session_count",autospec=True) as session:
                    self.assertEqual(proof.main(),0)
                    self.assertEqual(session.call_count,2)
                    self.assertEqual(paced.call_count,2)
                    self.assertEqual([c.args[0] for c in paced.call_args_list],[60.25,60.25])
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertFalse(errors)
        self.assertFalse(rejected)
        self.assertEqual(observed,[*proof.MP4_BOUNDARY,("declaration",proof.MAXIMUM_BYTES+1)])
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(rows[-1]["stage"],"boundary-complete")
        pacing = [row for row in rows if row["outcome"] == "paced"]
        self.assertEqual([row["reference"] for row in pacing],["companion-start","boundary-below-quarantine"])
        self.assertEqual([row["elapsedMonotonicMs"] for row in pacing],[60250,60250])
        self.assertNotIn(TOKEN,self.log.read_text())
        self.assertNotIn(GRANT,self.log.read_text())
        receipt=self.path/"boundary-receipt.json"
        argv=["mediainfo_http.py","verify-boundary-evidence",str(self.log),"a"*40,
              "sha256:"+"b"*64,VERSION,str(receipt)]
        with patch.object(proof.sys,"argv",argv):
            self.assertEqual(proof.main(),0)
        projection=json.loads(receipt.read_text())
        self.assertEqual(projection["cases"],2)
        self.assertEqual(projection["logSha256"],hashlib.sha256(self.log.read_bytes()).hexdigest())
        # The projection is mandatory; missing, mutated, duplicate, or mismatched
        # rows must not turn a successful synthetic exit into a receipt.
        def change(stage,outcome,**fields):
            return [{**row,**fields} if row["stage"]==stage and row["outcome"]==outcome else row
                    for row in rows]
        invalid=[
            rows[:-1],
            [row for row in rows if row["stage"]!="boundary-rate-policy"],
            change("boundary-rate-policy","verified",maximumRequests=2),
            [row for row in rows if row["stage"]!="boundary-at-rate-window"],
            change("boundary-at-rate-window","paced",elapsedMonotonicMs=59999),
            change("boundary-at-rate-window","paced",elapsedWallMs=59999),
            change("boundary-at-rate-window","paced",waitMs=60251),
            change("boundary-at-rate-window","paced",reference="companion-start"),
            [next(row for row in rows if row["stage"]=="boundary-at-rate-window"),
             *[row for row in rows if row["stage"]!="boundary-at-rate-window"]],
            [row for row in rows if not (row["stage"]=="boundary-below-durable" and row["outcome"]=="accepted")],
            change("boundary-at-durable","accepted",scanner="clamav:1.5.5-1"),
            change("boundary-at-quarantine","byte-bound",byteSize=proof.MAXIMUM_BYTES+1),
            change("boundary-at-safe-preview","safe-preview-verified",height=160),
            change("boundary-over-declaration","declaration-rejected",grantSessionCreated=True),
            change("boundary-over-declaration","http-success",httpStatus=413),
            [{**rows[0],"sourceCommit":"c"*40},*rows[1:]],
            [{**rows[0],"imageId":"sha256:"+"d"*64},*rows[1:]],
            [rows[0],*rows],
            [*rows[:-1],{**rows[-1],"stage":"unrecognized"},rows[-1]],
        ]
        for index,bad in enumerate(invalid):
            with self.subTest(index=index):
                path=self.path/f"bad-{index}.jsonl"
                path.write_text("".join(json.dumps(row)+"\n" for row in bad))
                forbidden=self.path/f"bad-{index}.json"
                with self.assertRaises(proof.Failure):
                    proof.verify_boundary_evidence(path,"a"*40,"sha256:"+"b"*64,VERSION,forbidden)
                self.assertFalse(forbidden.exists())



    def test_declaration_cannot_misreport_put_or_leak_grant(self):
        instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,[])
        instance.token=TOKEN
        class Reply(io.BytesIO):
            def __init__(self, code, result, headers):
                super().__init__(json.dumps(result).encode()); self.code=code; self.headers=headers
        good={"Cache-Control":"private, no-store"}
        examples=[
            (422,{"detail":"media_integrity_failed"},good),
            (413,{"detail":"media_quota_object_exceeded"},good),
            (422,{"detail":"media_quota_object_exceeded","uploadGrant":GRANT},good),
            (422,{"detail":"media_quota_object_exceeded"},{**good,"Upload-Grant":GRANT}),
            (422,{"detail":"media_quota_object_exceeded"},{}),
        ]
        for code,result,headers in examples:
            with self.subTest(code=code,result=result.keys(),headers=headers.keys()):
                with patch.object(instance.opener,"open",return_value=Reply(code,result,headers)), \
                     patch.object(instance,"declaration_session_count",autospec=True):
                    with self.assertRaises(proof.Failure):
                        instance.reject_boundary_declaration()

    def test_boundary_rate_limit_single_bounded_retry(self):
        instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,[])
        instance.stage="boundary-at-quarantine"
        class Reply(io.BytesIO):
            def __init__(self, code, result, headers):
                super().__init__(json.dumps(result).encode()); self.code=code; self.headers=headers
        with patch.object(instance.opener,"open",side_effect=[
            Reply(429,{"detail":"media_rate_limit_exceeded"},{"Retry-After":"60"}),
            Reply(200,{"id":ASSET+"1"},{}),
        ]) as opened, patch.object(proof.time,"sleep") as sleep:
            result=instance.http("PUT","/media/v1/assets/"+ASSET+"1/content",200,payload=b"fixture")
            self.assertEqual(result,{"id":ASSET+"1"})
            self.assertEqual(opened.call_count,2)
            sleep.assert_called_once_with(60.25)
        with patch.object(instance.opener,"open",return_value=Reply(
            429,{"detail":"media_rate_limit_exceeded"},{"Retry-After":"61"})), \
             patch.object(proof.time,"sleep") as sleep:
            with self.assertRaises(proof.Failure):
                instance.http("PUT","/media/v1/assets/"+ASSET+"1/content",200,payload=b"fixture")
            sleep.assert_not_called()

    def test_declaration_session_count_nonzero_or_error(self):
        instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,[])
        for status, out in [(0,"1\n"),(1,"0\n"),(0,"0\nunexpected")]:
            with self.subTest(status=status,out=out):
                with patch.object(proof.subprocess,"run",return_value=proof.subprocess.CompletedProcess([],status,out,"")):
                    with self.assertRaises(proof.Failure):
                        instance.declaration_session_count()
        with patch.object(proof.subprocess,"run",return_value=proof.subprocess.CompletedProcess([],0,"0\n","")):
            instance.declaration_session_count()

    def test_effective_boundary_rate_policy_is_verified_and_fail_closed(self):
        instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,["compose"])
        valid=proof.subprocess.CompletedProcess([],0,"[60000, 1]\n","")
        with patch.object(proof.subprocess,"run",return_value=valid) as run:
            instance.boundary_rate_policy()
            self.assertIn("media_upload_complete",run.call_args.args[0][-1])
            self.assertEqual(run.call_args.kwargs["timeout"],8)
        record=json.loads(self.log.read_text().splitlines()[-1])
        self.assertEqual((record["windowMs"],record["maximumRequests"]),(60000,1))
        for rc,text in [(1,"[60000,1]"), (0,"[60000,2]"),(0,"[120000,1]"),
                        (0,"[60000,false]"),(0,"[60000.0,1]"),(0,"secret-not-json"),
                        (0,"x"*129)]:
            with self.subTest(rc=rc,text=text):
                with patch.object(proof.subprocess,"run",return_value=proof.subprocess.CompletedProcess([],rc,text,"private-stderr")):
                    with self.assertRaisesRegex(proof.Failure,"boundary-rate-policy-unverified"):
                        instance.boundary_rate_policy()
        self.assertNotIn("secret-not-json",self.log.read_text())
        self.assertNotIn("private-stderr",self.log.read_text())

    def test_boundary_pacing_anchors_only_to_verified_completion_and_waits_remaining(self):
        clock=[0,1_800_000_000_000_000_000]
        def current(): return tuple(clock)
        def pause(seconds):
            delta=round(seconds*1_000_000_000)
            clock[0]+=delta
            clock[1]+=delta
        with patch.object(proof.Proof,"boundary_clock",side_effect=current), \
             patch.object(proof.Proof,"boundary_pause",side_effect=pause) as sleep:
            instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,[])
            with self.assertRaisesRegex(proof.Failure,"boundary-rate-window-anchor"):
                instance.pace_boundary_upload("boundary-at")
            sleep.assert_not_called()
            instance.pace_boundary_upload("boundary-below")
            sleep.assert_called_once_with(60.25)
            data=b"synthetic"
            sha=hashlib.sha256(data).hexdigest()
            with patch.object(instance,"http",side_effect=[
                 {"id":ASSET+"1","uploadGrant":GRANT},
                 {"id":ASSET+"1","status":"quarantined","sha256":sha}]):
                instance.upload("test.mp4","video/mp4",data,"boundary-below")
            elapsed_ms=36321
            clock[0]+=elapsed_ms*1_000_000
            clock[1]+=elapsed_ms*1_000_000
            instance.pace_boundary_upload("boundary-at")
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[60.25,23.929])
            paced=[r for r in map(json.loads,self.log.read_text().splitlines()) if r["outcome"]=="paced"]
            self.assertEqual(paced[-1]["waitMs"],23929)
            self.assertEqual(paced[-1]["elapsedMonotonicMs"],60250)
            # A monotonic wait alone cannot hide wall-clock regression.
            clock[1]-=2_000_000_000
            with self.assertRaisesRegex(proof.Failure,"boundary-rate-window-clock"):
                instance.pace_boundary_upload("boundary-at")

    def test_transport_error_is_safe_diagnostic_not_a_retry(self):
        instance=proof.Proof("http://127.0.0.1:1","a"*40,"sha256:"+"b"*64,self.log,[])
        instance.stage="boundary-at-quarantine"
        for failure,category in [
            (URLError(ConnectionResetError(104,"private-connection-token")),"peer-closed-before-response"),
            (BrokenPipeError(32,"private-pipe-token"),"peer-closed-before-response"),
            (TimeoutError("private-timeout-token"),"timeout-before-response"),
            (ConnectionRefusedError(111,"private-refused-token"),"connection-refused"),
            (URLError("private-url-token"),"other-transport"),
        ]:
            with self.subTest(category=category):
                with patch.object(instance.opener,"open",side_effect=failure) as opened, \
                     patch.object(proof.time,"sleep") as sleep:
                    with self.assertRaisesRegex(proof.Failure,"http-transport"):
                        instance.http("PUT","/media/v1/assets/"+ASSET+"1/content",200,payload=b"fixture")
                    self.assertEqual(opened.call_count,1)
                    sleep.assert_not_called()
                row=json.loads(self.log.read_text().splitlines()[-1])
                self.assertEqual((row["outcome"],row["transportFailure"],row["requestAttempt"]),
                                 ("transport-failed",category,1))
                self.assertNotIn("httpStatus",row)
        self.assertNotIn("private-",self.log.read_text())

if __name__ == "__main__":
    unittest.main()

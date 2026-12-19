import hashlib
import json
import unittest

from run_evidence import (MISMATCH_PREFIX, SEQ_LINE, SEQ_PREFIX, SEQ_ROWS,
                          SequenceRuntimeEvidence)


ENV = {"GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1"}


def preimage(**kw):
    return dict(environment=dict(lang="en-US", dir="ltr", fontSize="16px",
                                 forced=False, light=True, motion=False, layout=None),
                runtime=dict(browserVersion="159.0.1", platform="linux", architecture="x64",
                             kernel="7.0.0-1020-azure", node="24.20.0", runnerImage="ubuntu24",
                             runnerVersion="20261129.29.1", fontsHash="a" * 64), **kw)


def line(tag, obj):
    return tag + json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def record(d=None):
    serialized = json.dumps(d if d is not None else preimage(), separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    return line(SEQ_PREFIX, dict(schemaVersion=1, environmentHash=digest,
                                 serializedPreimage=serialized)), digest


def pair(h, state="workspace-records", expected="e" * 64):
    return line(MISMATCH_PREFIX, dict(schemaVersion=1, state=state,
                                      expectedEnvironment=expected, actualEnvironment=h))


class RuntimeProjection(unittest.TestCase):
    def test_exact_hash_without_private_runtime_or_case_attribution(self):
        e, h = record(preimage(browser="chromium", deviceScaleFactor=1.0))
        t = SequenceRuntimeEvidence()
        for n in range(0, len(e + pair(h)), 37):
            t.feed((e + pair(h))[n:n + 37])
        self.assertEqual(t.report(5, ENV), dict(step=5, source="a" * 40, run="123", attempt="1",
                        status="observed-suite-environment-mismatch",
                        expectedEnvironment="e" * 64, actualEnvironment=h))

    def test_missing_and_cross_case_are_not_paired(self):
        e, h = record()
        t = SequenceRuntimeEvidence()
        t.feed(e + pair("b" * 64))
        self.assertEqual(t.report(5, ENV)["status"], "actual-preimage-unavailable")
        t.feed(pair(h, "workspace-schema"))
        self.assertEqual(t.report(5, ENV)["status"], "ambiguous")
        t = SequenceRuntimeEvidence()
        t.feed(e + pair(h) + pair(h, "workspace-schema"))
        self.assertEqual(t.report(5, ENV)["status"], "ambiguous")

    def test_bad_hash_cap_invalid_json_and_private_fields(self):
        e, h = record()
        cases = [e.replace(h.encode(), b"b" * 64),
                 record(preimage(browser="secret-value"))[0],
                 record(preimage(deviceScaleFactor=True))[0],
                 record(preimage(private="secret-value"))[0],
                 e.replace(b'"schemaVersion":1,', b'"schemaVersion":true,'),
                 e.replace(b'"schemaVersion":1,', b'"schemaVersion":1,"schemaVersion":1,'),
                 pair("b" * 64, expected="../../private"), pair(h, expected=h),
                 SEQ_PREFIX + b" " * SEQ_LINE + b"\n", e * (SEQ_ROWS + 1)]
        for item in cases:
            with self.subTest(size=len(item)):
                t = SequenceRuntimeEvidence()
                t.feed(item + e + pair(h))
                self.assertEqual(t.report(5, ENV)["status"], "invalid-or-over-budget")

    def test_unanchored_markers_and_long_line_tail_are_ignored(self):
        e, h = record()
        t = SequenceRuntimeEvidence()
        t.feed(b"x" * (SEQ_LINE + 1))
        t.feed(e)
        t.feed(b"private-value " + pair(h))
        self.assertEqual(t.report(5, ENV)["status"], "mismatch-not-observed")
        self.assertEqual(t.report(5, {})["status"], "unavailable-source")


if __name__ == "__main__":
    unittest.main()

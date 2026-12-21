"""Retain only bounded, typed inspector metadata even when the native process emits nothing."""
import argparse
import json
from pathlib import Path
import re

LIMIT = 32 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
HASH = re.compile(r"[0-9a-f]{64}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
LABEL = re.compile(r"[A-Za-z0-9_.-]{1,96}")
STATES = {"passed", "failed"}
OPUS_FIXTURE = "opus-large-chain.ogg.gz"
OPUS_ARCHIVE = {"bytes": 75_696, "sha256": "57fe244b8eb411121bf2e8a78f46694fce65a4a107d72fa44d191eb5a3c79799"}
OPUS_EXPANDED = {"bytes": 6_942_212, "sha256": "4111ad850663dc8f97dbf75b88704bb310d1d5def87899c9cdf42abc9c9e94e8"}
OPUS_DURATION_ERROR = "media_duration_limit_exceeded"
OPUS_FIELDS = {"expectedVerifiedMs", "durationLimit", "archive", "expanded"}


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate metadata")
    return result


def matches(v, pattern):
    return type(v) is str and pattern.fullmatch(v) is not None


def allowed(row, schema, required):
    return (type(row) is dict and required <= set(row) <= set(schema)
            and all(schema[name](value) for name, value in row.items()))


def bounded(v):
    return type(v) is int and 0 <= v <= 28_800_000_000_000


def state(v):
    return type(v) is str and v in STATES


def label(v):
    return matches(v, LABEL)


def sha256(v):
    return matches(v, HASH)


def native_payload(value):
    # MediaInfo observation is a float; native independently verified ms is int.
    def observed_ms(v):
        return v is None or type(v) in (int, float) and 0 <= v <= 28_800_000

    def exact_blob(v, expected):
        return (allowed(v, {"bytes": bounded, "sha256": sha256}, {"bytes", "sha256"})
                and v == expected)

    duration_limit = {"capMs": lambda v: type(v) is int and v == 229_999,
                      "expectedError": lambda v: v == OPUS_DURATION_ERROR,
                      "actualError": lambda v: v == OPUS_DURATION_ERROR,
                      "status": lambda v: v == "passed"}
    audio = {"fixture":label, "mediainfoMs":observed_ms, "verifiedMs":bounded,
             "status":state, "stage":label, "error":label,
             "expectedVerifiedMs":lambda v:type(v) is int and v == 230_000,
             "durationLimit":lambda v:allowed(v, duration_limit, set(duration_limit)),
             "archive":lambda v:exact_blob(v, OPUS_ARCHIVE),
             "expanded":lambda v:exact_blob(v, OPUS_EXPANDED)}

    def audio_row(r):
        if not allowed(r, audio, {"fixture", "status"}):
            return False
        required_opus = r["fixture"] == OPUS_FIXTURE and r["status"] == "passed"
        return ((set(r) & OPUS_FIELDS) == (OPUS_FIELDS if required_opus else set())
                and (not required_opus or r.get("verifiedMs") == 230_000))
    transport = {"case":label, "bytes":bounded, "sha256":sha256, "status":state,
                 "diagnostic":label, "helperExit":lambda v:type(v) is int and -255 <= v <= 255,
                 "receiptBytes":lambda v:type(v) is int and 0 <= v <= 81,
                 "durationNs":bounded, "frames":bounded}
    def audio_rows(v):
        return type(v) is list and len(v) <= 10 and all(
            audio_row(r) for r in v)
    def transport_rows(v):
        return type(v) is list and len(v) <= 2 and all(
            allowed(r,transport,{"case","bytes","sha256","status"}) for r in v)
    def webm(v):
        return allowed(v,{"kind":label,"fixture":label,"fixtureSha256":sha256,"status":state,
                          "cases":transport_rows,"error":label},
                       {"kind","fixture","fixtureSha256","status","cases"})
    def saved_pair(v):
        if type(v) is not dict:
            return False
        common = {"fixture": lambda x: x == "saved-vp8-opus-no-duration.webm", "status": state}
        if v.get("status") == "failed":
            failed = {**common, "stage": label, "error": label}
            return allowed(v, failed, set(failed))
        exact = {"bytes": 92952, "mediainfoPlaybackMs": 2500, "pcmPlaybackNs": 2_500_000_000,
                 "pcmMuxNs": 2_508_000_000, "nativeMuxNs": 2_508_000_000,
                 "videoFrames": 25, "audioPackets": 126, "width": 320, "height": 240, "streams": 2}
        schema = {**common, **{k: (lambda x, n=n: type(x) is int and x == n) for k, n in exact.items()},
                  "sha256": lambda x: x == "2c3715c91dbcc88771b00770f411cf680116cc1ccc2170f8ce29f3991ee7fbe0",
                  "mediainfoFastDurationMissing": lambda x: x is True,
                  "truncated": lambda x: x == {"pcm": "length_or_budget", "native": "media_webm_structure_incomplete"}}
        return v.get("status") == "passed" and allowed(v, schema, set(schema))

    if type(value) is not dict:
        return False
    if set(value)=={"status","stage","error"}:
        return value["status"]=="failed" and label(value["stage"]) and label(value["error"])
    if not allowed(value,{"status":state,"fixtures":audio_rows,"webmTransport":webm,"webmSavedPair":saved_pair},
                   {"status","fixtures","webmTransport","webmSavedPair"}):
        return False
    if value["status"] == "passed":
        audio_names = {"flac-ogg-single.ogg", "opus-eos.ogg", "vorbis-eos.ogg",
                       "vorbis-mixed-rate-chain.ogg", OPUS_FIXTURE}
        audio_results = value["fixtures"]
        webm_result = value["webmTransport"]
        if (len(audio_results) != len(audio_names)
                or {r["fixture"] for r in audio_results} != audio_names
                or any(r["status"] != "passed" for r in audio_results)
                or webm_result["status"] != "passed"
                or value["webmSavedPair"]["status"] != "passed"
                or {r["case"] for r in webm_result["cases"]} !=
                    {"padded-pipe", "truncated-original-media"}
                or any(r["status"] != "passed" for r in webm_result["cases"])):
            return False
    return True


def classify(source):
    try:
        with source.open("rb") as f:
            raw = f.read(LIMIT + 1)
        if not raw:
            return "empty", False, None
        if len(raw) > LIMIT:
            return "invalid", True, None
        value = json.loads(raw, object_pairs_hook=unique)
        if not native_payload(value):
            return "invalid", True, None
        return "valid", True, value
    except OSError:
        return "unavailable", False, None
    except (ValueError, RecursionError):
        return "invalid", True, None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--native-output",type=Path,required=True)
    p.add_argument("--receipt",type=Path,required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--image",required=True)
    p.add_argument("--exit",type=int,required=True)
    a=p.parse_args()
    evidence,present,native=classify(a.input)
    receipt = {"schemaVersion":1,
               "stage":"exact-image-native-fixtures",
               "sourceCommit": a.source if matches(a.source,SHA) else None,
               "imageId": a.image if matches(a.image,IMAGE) else None,
               "dockerExit": a.exit if 0 <= a.exit <= 255 else None,
               "nativeJsonPresent":present,"nativeJsonState":evidence,
               "nativeStatus":native["status"] if native else None}
    receipt["status"]="passed" if (a.exit==0 and native and native["status"]=="passed"
                                 and receipt["sourceCommit"] and receipt["imageId"]) else "failed"
    a.receipt.write_text(json.dumps(receipt,sort_keys=True)+"\n",encoding="utf-8")
    if native:
        a.native_output.write_text(json.dumps(native,sort_keys=True)+"\n",encoding="utf-8")
    return 0 if receipt["status"]=="passed" else 1


if __name__=="__main__":
    raise SystemExit(main())

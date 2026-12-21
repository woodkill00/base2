"""Derive exact tiny-VP9 byte/pipe controls. No large encoded media is generated."""
import argparse
import hashlib
import json
import time
from pathlib import Path

SOURCE = "1355b8bb614bd282184fd2841cfbe1e6cedfbab79469973b6fbb18a02da789c4"
TARGET = 15 * 1024**2 + 1


def require(ok):
    if not ok:
        raise ValueError("unexpected pinned WebM element or control")


def vint(data, p, *, identifier=False):
    require(0 <= p < len(data) and data[p] != 0)
    width = 9 - data[p].bit_length()
    require(p + width <= len(data))
    x = int.from_bytes(data[p:p+width], "big")
    return (x if identifier else x ^ (1 << (7*width))), p+width, width


def size_field(value, width):
    aux = 1 << (7*width)
    require(0 <= value < aux-1)
    return (aux | value).to_bytes(width, "big")


def elements(data, start, end):
    while start < end:
        kind, size_at, _ = vint(data, start, identifier=True)
        size, payload, width = vint(data, size_at)
        require(size < (1 << (7*width))-1 and payload+size <= end)
        yield kind, start, payload, payload+size
        start = payload+size
    require(start == end)


def controls(source):
    require(len(source) == 1737 and hashlib.sha256(source).hexdigest() == SOURCE)
    head, head_size_at, _ = vint(source, 0, identifier=True)
    head_n, head_start, _ = vint(source, head_size_at)
    segment, size_at, _ = vint(source, head_start+head_n, identifier=True)
    n, start, width = vint(source, size_at)
    require(head == 0x1A45DFA3 and segment == 0x18538067 and n == (1<<(7*width))-1)
    orig = list(elements(source,start,len(source)))
    require(len(orig) == 6 and orig[-1][0] == 0x1F43B675)
    cluster = list(elements(source,orig[-1][2],orig[-1][3]))
    blocks = [(payload,end) for kind,_,payload,end in cluster if kind == 0xA3]
    require(len(blocks) == 6 and blocks[-1][1] == len(source))
    # Finite Segment with identical size-field width. No existing child, media
    # packet, timeline or segment-relative index byte moves or is rewritten.
    padding_bytes = TARGET-len(source)-5  # Void ID + four-byte finite size
    padded = (source[:size_at]+size_field(TARGET-start,width)+source[start:]
              +b"\xec"+size_field(padding_bytes,4)+bytes(padding_bytes))
    require(len(padded)==TARGET and padded[start:len(source)] == source[start:])
    children = list(elements(padded,start,len(padded)))
    require(children[:-1] == orig and children[-1] == (0xEC,len(source),len(source)+5,TARGET))
    # End inside the original final encoded block, not within appended padding.
    cut = (blocks[-1][0] + blocks[-1][1])//2
    require(blocks[-1][0] < cut < blocks[-1][1])
    truncated = source[:size_at]+size_field(cut-start,width)+source[start:cut]
    return padded,truncated


def native_report(fixture, *, decoder=None):
    # Called only by the MediaInfo-only exact-image native stage. Keep both
    # controls under one existing-sized wall budget and retain safe receipts.
    from api.services.media_inspector_webm import saved_webm_timeline, WebMTimelineError
    from api.services.media_inspector_backend import decoder_diagnostic, receive_diagnostic
    decoder = decoder or saved_webm_timeline
    result = {"kind": "container-padding-pipe-not-large-encoded-media",
              "fixture": "saved-vp9-no-duration.webm", "fixtureSha256": SOURCE,
              "status": "failed", "cases": []}
    try:
        with fixture.open("rb") as source:
            padded, truncated = controls(source.read(1738))
    except (OSError, ValueError):
        result["error"] = "webm_transport_fixture_identity_invalid"
        return result
    deadline = time.monotonic() + 6
    outcomes = ((padded, "padded-pipe", None),
                (truncated, "truncated-original-media", "media_webm_structure_incomplete"))
    for blob, name, expected_error in outcomes:
        entry = {"case": name, "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
                 "status": "failed"}
        try:
            result_ns = decoder(blob, deadline=deadline)
        except WebMTimelineError as exc:
            error = receive_diagnostic(decoder_diagnostic(exc))
            entry["diagnostic"] = error
            if type(exc.helper_exit) is int and -255 <= exc.helper_exit <= 255:
                entry["helperExit"] = exc.helper_exit
            if type(exc.receipt_bytes) is int and 0 <= exc.receipt_bytes <= 81:
                entry["receiptBytes"] = exc.receipt_bytes
            if expected_error is not None and str(exc) == expected_error:
                entry["status"] = "passed"
        except Exception:
            entry["diagnostic"] = "webm_transport_unexpected_helper_failure"
        else:
            if expected_error is None and result_ns == (600_000_000, 6):
                entry.update(status="passed", durationNs=600_000_000, frames=6)
            else:
                entry["diagnostic"] = "webm_transport_unexpected_native_result"
        result["cases"].append(entry)
    if all(case["status"] == "passed" for case in result["cases"]):
        result["status"] = "passed"
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("fixture",type=Path)
    p.add_argument("--native",action="store_true",help="invoke existing helper through real wrapper in exact pinned Alpine sandbox only")
    a=p.parse_args()
    source=a.fixture.read_bytes()
    padded,truncated=controls(source)
    for label,data in (("original",source),("padded-pipe",padded),("truncated-original-media",truncated)):
        print(label,len(data),hashlib.sha256(data).hexdigest())
    if a.native:
        report = native_report(a.fixture)
        print(json.dumps(report,sort_keys=True))
        raise SystemExit(report["status"] != "passed")
    else:
        print("fixture transformation only; native parser not run")


if __name__=="__main__":
    main()

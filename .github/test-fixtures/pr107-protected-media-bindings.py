import json
import os
from pathlib import Path
import sys

from required_visual_failure_details import binding_details

root = Path.cwd()
source = os.environ["GITHUB_SHA"]
tree = os.environ["MEDIA_SOURCE_TREE"]
run = os.environ["GITHUB_RUN_ID"]
attempt = os.environ["GITHUB_RUN_ATTEMPT"]
media = dict(observations=[], invalidReceipts=0, receiptTruncated=False,
             referenceBindings=[], referenceBindingsTruncated=False, referenceBindingsUnavailable=0)
counts, _, truncated = binding_details(root, source, tree, run, attempt, media)
bindings = sorted(media["referenceBindings"], key=lambda r: (r["project"], r["caseId"], r["reference"]))
report = dict(source=source, tree=tree, run=run, attempt=attempt, counts=counts,
              invalid=media["invalidReceipts"], unavailable=media["referenceBindingsUnavailable"],
              truncated=truncated or media["referenceBindingsTruncated"], bindings=bindings)
Path(sys.argv[1]).write_text(json.dumps(report, ensure_ascii=True) + "\n", encoding="utf-8")
for row in bindings:
    print("media-reference-binding " + json.dumps({k: v for k, v in row.items() if k != "frames"},
                                                   sort_keys=True, ensure_ascii=True))
print("media-reference-count", len(bindings), "unavailable", report["unavailable"],
      "truncated", report["truncated"])
assert len(bindings) == 35 and len({(r["project"], r["caseId"]) for r in bindings}) == 35
assert not any(report[k] for k in ("invalid", "unavailable", "truncated"))

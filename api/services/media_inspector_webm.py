"""Conservative timeline for complete saved single-track VP9 WebM, not a live input."""
import re
import subprocess
import tempfile
import time

HELPER = "/usr/bin/base2-mediainfo-webm-timeline"
# Match the inspector source-upload ceiling; the same stdin pipe is used.
CAP_BYTES = 25 * 1024**2
CAP_NS = 28_800_000_000_000
CAP_FRAMES = 10_000
OUTPUT = re.compile(rb"code=0 ns=([1-9][0-9]{0,13}) frames=([1-9][0-9]{0,4})\n")


class WebMTimelineError(ValueError):
    def __init__(self, code, *, helper_exit=None, receipt_bytes=None):
        super().__init__(code)
        self.helper_exit = helper_exit
        self.receipt_bytes = receipt_bytes


def saved_webm_timeline(content, *, deadline, clock=time.monotonic):
    if type(content) is not bytes or not 0 < len(content) <= CAP_BYTES:
        raise WebMTimelineError("media_webm_timeline_budget")
    available = deadline - clock()
    if not available > 0:
        raise WebMTimelineError("media_webm_timeline_budget")
    try:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                (HELPER,), input=content, stdout=output, stderr=subprocess.DEVNULL,
                timeout=min(6, available), check=False, close_fds=True,
                env={"LC_ALL": "C"}, cwd="/",
            )
            output.seek(0)
            receipt = output.read(81)
    except (OSError, subprocess.SubprocessError) as exc:
        raise WebMTimelineError("media_webm_timeline_helper") from exc
    context = {"helper_exit": result.returncode, "receipt_bytes": len(receipt)}
    if clock() >= deadline:
        raise WebMTimelineError("media_webm_timeline_budget", **context)
    if result.returncode in {2, 3, 4, 10, 11, 12, 13, 14, 15, 16}:
        raise WebMTimelineError("media_webm_structure_incomplete", **context)
    if result.returncode in {21, 22, 24, 25}:
        raise WebMTimelineError("media_webm_timeline_unqualified", **context)
    if result.returncode in {1, 23, 26}:
        raise WebMTimelineError("media_webm_timeline_budget", **context)
    if result.returncode:
        raise WebMTimelineError("media_webm_timeline_helper", **context)
    valid = OUTPUT.fullmatch(receipt) if len(receipt) <= 80 else None
    if not valid:
        raise WebMTimelineError("media_webm_timeline_receipt_invalid", **context)
    end, frames = (int(value) for value in valid.groups())
    if not 0 < end <= CAP_NS or not 2 <= frames <= CAP_FRAMES:
        raise WebMTimelineError("media_webm_timeline_receipt_invalid", **context)
    return end, frames

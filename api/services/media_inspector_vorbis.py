"""One narrowly supported audio timeline, within the existing inspector process bounds."""
from fractions import Fraction
import re
import subprocess
import tempfile
import time

# Vendored/refactored from the committed sequential_review.py finite-state parser;
# retain CRC, continuation, BOS/EOS, serial uniqueness, byte and page bounds.
from api.services.media_inspector_ogg_structure import MAX_BYTES, split_vorbis_links, ogg_crc, OggTopologyError

HELPER = "/usr/bin/base2-mediainfo-vorbis-timeline"
MAX_LINKS = 16
MAX_MS = 28_800_000
_FACT = re.compile(rb"([1-9]\d{3,5}) ([1-9]\d{0,10})\n")

class AudioTimelineError(ValueError):
    pass

def _native_fact(span, deadline):
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AudioTimelineError("media_audio_independent_verifier_budget")
        with tempfile.TemporaryFile() as output:
            run = subprocess.run(
                (HELPER,), input=span, stdout=output, stderr=subprocess.DEVNULL,
                timeout=min(8, remaining), check=False, close_fds=True, env={"LC_ALL": "C"}, cwd="/",
            )
            output.seek(0)
            text = output.read(25)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AudioTimelineError("media_audio_independent_verifier_failed") from exc
    fact = _FACT.fullmatch(text) if len(text) <= 24 else None
    if run.returncode != 0 or fact is None:
        raise AudioTimelineError("media_audio_independent_verifier_failed")
    return tuple(int(value) for value in fact.groups())

def certify_vorbis(data, *, cap_ms=MAX_MS, measure=None, checksum=ogg_crc):
    deadline = time.monotonic() + 18
    if measure is None:
        def native_measure(span):
            return _native_fact(span, deadline)
        measure = native_measure
    if type(data) is not bytes or not 0 < len(data) <= MAX_BYTES:
        raise AudioTimelineError("media_audio_independent_verifier_budget")
    if type(cap_ms) is not int or not 0 < cap_ms <= MAX_MS:
        raise AudioTimelineError("media_audio_independent_verifier_contract")
    try:
        links = split_vorbis_links(data, checksum=checksum)
    except OggTopologyError as exc:
        raise AudioTimelineError("media_audio_topology_unqualified") from exc
    if not 1 <= len(links) <= MAX_LINKS:
        raise AudioTimelineError("media_audio_topology_unqualified")
    total = Fraction(0)
    for _, start, end, header_rate, eos_samples in links:
        native_rate, decoded_samples = measure(data[start:end])
        if (native_rate, decoded_samples) != (header_rate, eos_samples):
            raise AudioTimelineError("media_audio_independent_measurement_mismatch")
        total += Fraction(decoded_samples * 1000, native_rate)
        if total > cap_ms:
            raise AudioTimelineError("media_duration_limit_exceeded")
    return total

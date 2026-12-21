"""Read-only, same-byte Opus timeline within the bounded inspector worker."""
from __future__ import annotations

import ctypes
from fractions import Fraction
from hashlib import sha256
import os
from pathlib import Path

from api.services.media_inspector_ogg_structure import MAX_OPUS_BYTES, OggTopologyError, ogg_crc, split_opus_links

MAX_LINKS = 16
MAX_MS = 28_800_000
RATE = 48_000  # Opus stream granules and decoded samples are always 48 kHz.
FRAMES = 4096
MAX_CALLS = 400_000  # hard process CPU/wall limits still apply at the inspector boundary.
LIBRARY = "/usr/lib/libopusfile.so.0"
LIBRARY_SHA256 = "d16d034e450af19afc7a4df04d31ade76051da1424dc40bc93b02b6a872a3928"


class OpusTimelineError(ValueError):
    """Typed, bounded reason suitable for worker error reporting."""


def _head(data: bytes) -> tuple[int, int]:
    # RFC OpusHead is the only packet on its BOS page. Family 0 needs no map.
    if (len(data) < 47 or data[:6] != b"OggS\0\x02"
            or data[6:14] != bytes(8) or data[18:22] != bytes(4)
            or data[26:28] != b"\x01\x13"
            or data[28:37] != b"OpusHead\x01" or data[46] != 0):
        raise OpusTimelineError("media_audio_opus_head_unqualified")
    channels = data[37]
    if channels not in (1, 2):
        raise OpusTimelineError("media_audio_opus_head_unqualified")
    return channels, int.from_bytes(data[38:40], "little")


def _library() -> ctypes.CDLL:
    # Runtime image is read-only and its full resolved ELF closure is attested
    # independently; this additionally checks the exact public library bytes.
    try:
        with Path(LIBRARY).open("rb") as f:
            payload = f.read(1024*1024 + 1)
        if not payload or len(payload) > 1024*1024 or sha256(payload).hexdigest() != LIBRARY_SHA256:
            raise OpusTimelineError("media_audio_opus_library_identity")
        return ctypes.CDLL(LIBRARY, mode=os.RTLD_NOW | os.RTLD_LOCAL)
    except OSError as exc:
        raise OpusTimelineError("media_audio_opus_library_unavailable") from exc


def _decode_count(read, tell, expected: int) -> int:
    decoded = 0
    for _ in range(MAX_CALLS):
        got, link = read()
        if got == 0:
            if decoded != expected or tell() != expected:
                raise OpusTimelineError("media_audio_opus_decoded_count_mismatch")
            return decoded
        if got < 0:  # including recoverable native holes; do not count a partial stream.
            raise OpusTimelineError("media_audio_opus_decode_error")
        if link != 0 or got > FRAMES or got > expected-decoded:
            raise OpusTimelineError("media_audio_opus_decoded_count_mismatch")
        decoded += got
    raise OpusTimelineError("media_audio_opus_call_budget")


def _measure(data: bytes, start: int, end: int, channels: int, expected: int) -> int:
    if (type(data) is not bytes or type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(data) <= MAX_OPUS_BYTES):
        raise OpusTimelineError("media_audio_opus_byte_budget")
    d = _library()
    p, i = ctypes.c_void_p, ctypes.c_int
    q = ctypes.c_int64
    def bind(name, args, result):
        try:
            f = getattr(d, name)
        except AttributeError as exc:
            raise OpusTimelineError("media_audio_opus_library_identity") from exc
        f.argtypes, f.restype = args, result
        return f
    open_memory = bind("op_open_memory", [p, ctypes.c_size_t, ctypes.POINTER(i)], p)
    seekable = bind("op_seekable", [p], i)
    count = bind("op_link_count", [p], i)
    nch = bind("op_channel_count", [p, i], i)
    total = bind("op_pcm_total", [p, i], q)
    tell = bind("op_pcm_tell", [p], q)
    read = bind("op_read_float", [p, ctypes.POINTER(ctypes.c_float), i, ctypes.POINTER(i)], i)
    free = bind("op_free", [p], None)

    if channels not in (1, 2) or type(expected) is not int or not 0 < expected <= RATE*(MAX_MS//1000):
        raise OpusTimelineError("media_audio_opus_count_unqualified")
    # c_char_p pins exact immutable bytes (including embedded NULs); libopusfile
    # consumes the explicit bounded length through its const memory API.
    source = ctypes.c_char_p(data)
    address = ctypes.cast(source, p).value
    if address is None:
        raise OpusTimelineError("media_audio_opus_open_failed")
    error = i(0)
    handle = open_memory(p(address + start), end - start, ctypes.byref(error))
    if not handle:
        raise OpusTimelineError("media_audio_opus_open_failed")
    try:
        if (error.value != 0 or seekable(handle) != 1 or count(handle) != 1
                or nch(handle, 0) != channels or total(handle, 0) != expected
                or tell(handle) != 0):
            raise OpusTimelineError("media_audio_opus_structure_mismatch")
        # We count complete decoded PCM frames without publishing the samples.
        # Float output avoids the int16 conversion while retaining full decode.
        frames = (ctypes.c_float * (FRAMES*channels))()
        def read_next():
            logical = i(-1)
            got = read(handle, frames, len(frames), ctypes.byref(logical))
            return got, logical.value
        return _decode_count(read_next, lambda: tell(handle), expected)
    finally:
        free(handle)
        del source  # native handle is closed before its in-memory backing is released


def certify_opus(data: bytes, *, cap_ms: int = MAX_MS, measure=None, checksum=ogg_crc) -> Fraction:
    """Return independently proved playback milliseconds; never a guess/fallback."""
    if type(data) is not bytes or not 0 < len(data) <= MAX_OPUS_BYTES:
        raise OpusTimelineError("media_audio_opus_byte_budget")
    if type(cap_ms) is not int or not 0 < cap_ms <= MAX_MS:
        raise OpusTimelineError("media_audio_opus_cap_invalid")
    try:
        links = split_opus_links(data, checksum=checksum)
    except OggTopologyError as exc:
        raise OpusTimelineError("media_audio_opus_topology_unqualified") from exc
    if not 1 <= len(links) <= MAX_LINKS:
        raise OpusTimelineError("media_audio_opus_topology_unqualified")
    sample_budget = cap_ms * (RATE//1000)
    samples = 0
    prev = 0
    for _, start, end, rate, expected in links:
        if start != prev or not start < end <= len(data) or rate != RATE or type(expected) is not int or expected <= 0:
            raise OpusTimelineError("media_audio_opus_topology_unqualified")
        prev = end
        channels, preskip = _head(data[start:min(end, start + 47)])
        # The checked topology owns EOS/granule evidence (EOS minus this head's
        # pre-skip). Do not recompute from MediaInfo or subtract pre-skip twice.
        if expected+preskip > (MAX_MS//1000)*RATE + 65535:
            raise OpusTimelineError("media_audio_opus_count_unqualified")
        samples += expected
        if samples > sample_budget:  # reject conservatively before expensive decode.
            raise OpusTimelineError("media_duration_limit_exceeded")
        actual = (_measure(data, start, end, channels, expected) if measure is None
                  else measure(data[start:end], channels, expected))
        if type(actual) is not int or actual != expected:
            raise OpusTimelineError("media_audio_opus_decoded_count_mismatch")
    if prev != len(data):
        raise OpusTimelineError("media_audio_opus_topology_unqualified")
    return Fraction(samples * 1000, RATE)

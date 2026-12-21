"""Count complete Layer III frames without trusting tag durations.

Only a bounded, contiguous stream with recognized frame lengths qualifies.
This is an admission upper bound, not a playback duration or a decoder.
"""
from fractions import Fraction
from math import lcm

# ISO MPEG Layer III bitrate indices, excluding free and reserved values.
_MPEG1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_LOW = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_BASE_RATES = (44100, 48000, 32000)
_TICKS = lcm(*_BASE_RATES)
_LIMIT_MS = 8 * 60 * 60 * 1000


class Mp3TimelineError(ValueError):
    pass


def bounded_layer3_milliseconds(content: bytes, *, maximum_ms: int = _LIMIT_MS) -> Fraction:
    if (type(content) is not bytes or not 4 <= len(content) <= 100 * 1024**2
            or type(maximum_ms) is not int or not 1 <= maximum_ms <= _LIMIT_MS):
        raise Mp3TimelineError('mp3_timeline_input')
    n = len(content)
    at = 0
    if content.startswith(b'ID3'):
        if (n < 10 or content[3] not in (2, 3, 4) or content[4] == 255
                or content[5] != 0 or any(b & 128 for b in content[6:10])):
            raise Mp3TimelineError('mp3_unsupported_id3')
        size = 0
        for b in content[6:10]:
            size = (size << 7) | b
        at = 10 + size
        if at + 4 > n:
            raise Mp3TimelineError('mp3_incomplete_id3')
    ticks = frames = 0
    while at < n:
        if frames and n - at == 128 and content[at:at + 3] == b'TAG':
            at = n
            break
        if n - at < 4 or frames >= 800_000:
            raise Mp3TimelineError('mp3_incomplete_or_frame_limit')
        a, b, c, d = content[at:at + 4]
        version, layer, rate_index, bitrate_index = (b >> 3) & 3, (b >> 1) & 3, (c >> 2) & 3, c >> 4
        if (a != 255 or b & 224 != 224 or version == 1 or layer != 1 or rate_index == 3
                or not 1 <= bitrate_index <= 14 or d & 3 == 2):
            raise Mp3TimelineError('mp3_unrecognized_frame')
        is_mpeg1 = version == 3
        rate = _BASE_RATES[rate_index] // {3: 1, 2: 2, 0: 4}[version]
        bitrate = (_MPEG1 if is_mpeg1 else _LOW)[bitrate_index]
        samples = 1152 if is_mpeg1 else 576
        length = ((144000 if is_mpeg1 else 72000) * bitrate // rate) + ((c >> 1) & 1)
        mono = d >> 6 == 3
        side_info = (17 if mono else 32) if is_mpeg1 else (9 if mono else 17)
        header_bytes = 4 + (0 if b & 1 else 2) + side_info
        if length <= header_bytes or at + length > n:
            raise Mp3TimelineError('mp3_incomplete_frame')
        at += length
        frames += 1
        ticks += samples * (_TICKS // rate)
        if ticks * 1000 > maximum_ms * _TICKS:
            raise Mp3TimelineError('mp3_duration_limit')
    if not frames or at != n:
        raise Mp3TimelineError('mp3_entire_stream_unproven')
    return Fraction(ticks * 1000, _TICKS)

"""Bounded native MediaInfo observations for the networkless inspector worker.

This module does not make upload-admission decisions. Its numbers are observations
until the caller proves the applicable container or codec timeline.
"""
from __future__ import annotations

import ctypes as c
import hashlib
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path

LIBRARY = Path('/usr/lib/libmediainfo.so.0')
LIBRARY_SHA256 = '51790f10e1d42ee58e291b6ad45469635bac5b4d9f3ca669c9e9b2c1edd4b159'
VERSION = '26.10'
FORMATS = {
    'MPEG Audio': 'audio/mpeg',
    'Ogg': 'audio/ogg',
    'MPEG-4': 'video/mp4',
    'WebM': 'video/webm',
}
NO_SEEK = (1 << 64) - 1


class MediaInfoError(ValueError):
    pass


@dataclass(frozen=True)
class Step:
    complete: bool
    seek: int | None


@dataclass(frozen=True)
class Observation:
    media_type: str
    duration_milliseconds: float | None
    width: int | None
    height: int | None
    stream_count: int


def _bounded_fields(kind: str, duration: str, width: str, height: str,
                    counts: tuple[int, ...]) -> Observation:
    if kind not in FORMATS or len(counts) != 6 or any(type(n) is not int or not 0 <= n <= 16 for n in counts):
        raise MediaInfoError('mediainfo_stream_shape')
    streams = sum(counts)
    if not 1 <= streams <= 16 or bool(width) != bool(height):
        raise MediaInfoError('mediainfo_stream_shape')
    media_type = FORMATS[kind]
    if media_type.startswith('video/') and (not width or not counts[0]):
        raise MediaInfoError('mediainfo_missing_video')
    if media_type.startswith('audio/') and (width or counts[0] or not counts[1]):
        raise MediaInfoError('mediainfo_missing_audio')
    try:
        w, h = (int(width), int(height)) if width else (None, None)
        ms = float(duration) if duration else None
    except (ValueError, OverflowError) as exc:
        raise MediaInfoError('mediainfo_numeric_field') from exc
    if w is not None and (h is None or w < 1 or h < 1 or w * h > 3840 * 2160):
        raise MediaInfoError('mediainfo_dimensions_limit')
    if ms is not None and (not math.isfinite(ms) or not 0 < ms <= 8 * 60 * 60 * 1000):
        raise MediaInfoError('mediainfo_duration_limit')
    return Observation(media_type, ms, w, h, streams)


class Driver:
    """Read only caller-owned bytes through MediaInfo's buffer interface."""

    def __init__(self, *, full_parse: bool = False) -> None:
        with LIBRARY.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != LIBRARY_SHA256:
                raise MediaInfoError('mediainfo_library_digest')
        lib = c.CDLL(str(LIBRARY), mode=os.RTLD_NOW | os.RTLD_LOCAL)
        p, n, u, b = c.c_void_p, c.c_size_t, c.c_uint64, c.c_char_p

        def bind(name, args, result):
            fn = getattr(lib, 'MediaInfoA_' + name)
            fn.argtypes, fn.restype = args, result
            return fn

        self._start = bind('Open_Buffer_Init', [p, u, u], n)
        self._feed = bind('Open_Buffer_Continue', [p, p, n], n)
        self._seek = bind('Open_Buffer_Continue_GoTo_Get', [p], u)
        self._finish = bind('Open_Buffer_Finalize', [p], n)
        self._get = bind('Get', [p, n, n, b, n, n], b)
        self._count = bind('Count_Get', [p, n, n], n)
        option = bind('Option', [p, b, b], b)
        self._delete = bind('Delete', [p], None)
        self._handle = bind('New', [], p)()
        self._accepted = False
        if not self._handle:
            raise MediaInfoError('mediainfo_handle')
        try:
            reported = (option(self._handle, b'Info_Version', b'') or b'').decode('ascii')
            if reported != f'MediaInfoLib - v{VERSION}':
                raise MediaInfoError('mediainfo_version')
            if full_parse:
                option(self._handle, b'ParseSpeed', b'1')
                if option(self._handle, b'ParseSpeed_Get', b'') != b'1.000':
                    raise MediaInfoError('media_webm_timeline_helper')
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._handle:
            self._delete(self._handle)
            self._handle = None

    def start(self, total: int, offset: int) -> None:
        self._start(self._handle, total, offset)

    def feed(self, data: memoryview) -> Step:
        buf = c.create_string_buffer(bytes(data))
        status = self._feed(self._handle, buf, len(data))
        self._accepted |= bool(status & 1)
        seek = self._seek(self._handle)
        return Step(bool(status & 8) and seek == NO_SEEK, None if seek == NO_SEEK else seek)

    def _read(self, stream: int, field: bytes) -> str:
        b = self._get(self._handle, stream, 0, field, 1, 0) or b''
        if len(b) > 128:
            raise MediaInfoError('mediainfo_field_length')
        return b.decode('ascii', 'strict')

    def finish(self) -> Observation:
        self._finish(self._handle)
        if not self._accepted:
            raise MediaInfoError('mediainfo_unrecognized')
        counts = tuple(self._count(self._handle, k, c.c_size_t(-1).value) for k in range(1, 7))
        return _bounded_fields(self._read(0, b'Format'), self._read(0, b'Duration'),
                               self._read(1, b'Width') if counts[0] else '',
                               self._read(1, b'Height') if counts[0] else '', counts)



def observe(content: bytes, expected_type: str, *, driver_factory=Driver, clock=time.monotonic, deadline=None) -> Observation:
    """Observe bounded bytes. Must be called under the worker's existing OS limits."""
    if type(content) is not bytes or not 1 <= len(content) <= 100 * 1024**2 or expected_type not in FORMATS.values():
        raise MediaInfoError('mediainfo_input_invalid')
    local_deadline = clock() + 20
    deadline = local_deadline if deadline is None else min(local_deadline, deadline)

    def checked(fn, *args):
        if clock() >= deadline:
            raise MediaInfoError('mediainfo_deadline')
        result = fn(*args)
        if clock() >= deadline:
            raise MediaInfoError('mediainfo_deadline')
        return result

    driver = driver_factory()
    try:
        if clock() >= deadline:
            raise MediaInfoError('mediainfo_deadline')
        data = memoryview(content)
        pos = total = 0
        seeks: set[int] = set()
        checked(driver.start, len(data), 0)
        for _ in range(4096):
            if pos == len(data):
                break
            chunk = data[pos:pos + 64 * 1024]
            total += len(chunk)
            if total > 200 * 1024**2:
                raise MediaInfoError('mediainfo_read_budget')
            step = checked(driver.feed, chunk)
            if type(step) is not Step or type(step.complete) is not bool:
                raise MediaInfoError('mediainfo_step')
            if step.seek is not None:
                target = step.seek
                if (step.complete or type(target) is not int or not 0 <= target < len(data)
                        or target in seeks or len(seeks) >= 32):
                    raise MediaInfoError('mediainfo_seek')
                seeks.add(target)
                pos = target
                checked(driver.start, len(data), pos)
            elif step.complete:
                break
            else:
                pos += len(chunk)
        else:
            raise MediaInfoError('mediainfo_iteration_budget')
        info = checked(driver.finish)
        if type(info) is not Observation or info.media_type != expected_type:
            raise MediaInfoError('mediainfo_type_mismatch')
        return info
    finally:
        driver.close()

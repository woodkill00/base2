"""One-shot hostile-byte decoder, executed only in the networkless inspector."""

from __future__ import annotations
import base64
import hashlib
import importlib.metadata
import json
import resource
import subprocess
import sys
from api.services.media_inspector_backend import decoder_diagnostic, selected_backend
from api.services.media_inspector_pdf import generate_inspector_pdf_preview, inspector_qpdf_version
from api.services.media_library_parser import probe_media_no_network
from api.services.media_library_processor import generate_media_preview

ALLOWED_TYPES = {
    'image/jpeg',
    'image/png',
    'image/webp',
    'application/pdf',
    'audio/mpeg',
    'audio/ogg',
    'video/mp4',
    'video/webm',
}
MAX_INPUT_BYTES = 100 * 1024 * 1024


def _ffprobe_version() -> str:
    completed = subprocess.run(
        ['/usr/bin/ffprobe', '-version'],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
        shell=False,
        close_fds=True,
        env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': '/nonexistent'},
    )
    first = (
        completed.stdout.splitlines()[0].decode('ascii')
        if completed.returncode == 0 and completed.stdout
        else ''
    )
    parts = first.split()
    if len(parts) < 3 or parts[:2] != ['ffprobe', 'version']:
        raise ValueError('media_decoder_identity_invalid')
    return parts[2][:64]


def _mediainfo_measurements(content: bytes, media_type: str) -> tuple[dict[str, int | float], str]:
    from api.services.media_inspector_mediainfo import Driver, VERSION, observe
    import time

    # This decoder child is already non-root and networkless. Preserve the
    # tighter parser ceilings previously used for the nested ffprobe process.
    for key, limit in ((resource.RLIMIT_CPU, 10), (resource.RLIMIT_AS, 512 * 1024**2)):
        soft, hard = resource.getrlimit(key)
        wanted = min((v for v in (soft, hard, limit) if v != resource.RLIM_INFINITY))
        resource.setrlimit(key, (wanted, wanted))
    deadline = time.monotonic() + 20
    info = observe(content, media_type, deadline=deadline)
    result: dict[str, int | float] = {'streams': info.stream_count}
    if media_type == 'audio/mpeg':
        from api.services.media_inspector_mp3_timeline import bounded_layer3_milliseconds

        bound = bounded_layer3_milliseconds(content)
        if info.duration_milliseconds is not None and info.duration_milliseconds > bound + 1:
            raise ValueError('media_mp3_timeline_disagreement')
        # The bound enforces admission. Never publish it as playback duration.
    elif media_type == 'audio/ogg':
        from api.services.media_inspector_flac import certify_flac
        from api.services.media_inspector_ogg_structure import native_ogg_checksum
        from api.services.media_inspector_opus import certify_opus
        from api.services.media_inspector_vorbis import certify_vorbis

        # Format dispatch is only a selector. Both verifiers independently
        # validate all Ogg pages, link sequencing and native sample counts.
        if content[28:36] == b'OpusHead':
            # Retain a small margin under the unchanged hard process cap
            # for native handle cleanup and bounded error reporting.
            cpu_deadline = resource.getrlimit(resource.RLIMIT_CPU)[0] - 0.2
            duration = certify_opus(content, checksum=native_ogg_checksum(),
                                    deadline=deadline, cpu_deadline=cpu_deadline)
        elif content[28:35] == b'\x01vorbis':
            duration = certify_vorbis(content, checksum=native_ogg_checksum())
        elif content[28:33] == b'\x7fFLAC':
            duration = certify_flac(content, checksum=native_ogg_checksum())
        else:
            raise ValueError('media_ogg_native_timeline_not_qualified')
        result['durationSeconds'] = float(duration / 1000)
    elif info.duration_milliseconds is not None:
        result['durationSeconds'] = info.duration_milliseconds / 1000
    elif media_type == 'video/webm':
        from api.services.media_inspector_webm import WebMTimelineError, corroborate_saved_vp8_opus, saved_webm_timeline

        def full_observe():
            return observe(content, media_type, driver_factory=lambda: Driver(full_parse=True), deadline=deadline)

        if info.stream_count == 2:
            timeline_ns = corroborate_saved_vp8_opus(content, info, full_observe, deadline=deadline)
        else:
            timeline_ns, _ = saved_webm_timeline(content, deadline=deadline)
            full = full_observe()
            if (full.duration_milliseconds is None
                    or abs(full.duration_milliseconds * 1_000_000 - timeline_ns) > 1_000_000
                    or (info.width, info.height, info.stream_count)
                    != (full.width, full.height, full.stream_count)):
                raise WebMTimelineError('media_webm_timeline_disagreement')
        result['durationSeconds'] = timeline_ns / 1_000_000_000
    else:
        raise ValueError('media_video_timeline_missing')
    if info.width is not None and info.height is not None:
        result['pixels'] = info.width * info.height
    return result, VERSION

def decode(content: bytes, media_type: str) -> dict:
    if media_type not in ALLOWED_TYPES or not 1 <= len(content) <= MAX_INPUT_BYTES:
        raise ValueError('media_inspector_request_invalid')
    measurements: dict[str, int | float] = {}
    if media_type.startswith(('audio/', 'video/')):
        if selected_backend() == 'mediainfo':
            measurements, decoder_version = _mediainfo_measurements(content, media_type)
            decoder_name = 'mediainfo'
        else:
            probe = probe_media_no_network(content, media_type)
            if probe.duration_seconds is not None:
                measurements['durationSeconds'] = probe.duration_seconds
            measurements['streams'] = probe.stream_count
            if probe.width is not None and probe.height is not None:
                measurements['pixels'] = probe.width * probe.height
            decoder_name, decoder_version = 'ffprobe', _ffprobe_version()
    elif media_type == 'application/pdf':
        decoder_name, decoder_version = 'qpdf', inspector_qpdf_version()
    else:
        decoder_name, decoder_version = 'pillow', importlib.metadata.version('Pillow')
    preview = (
        generate_inspector_pdf_preview(content=content) if media_type == 'application/pdf'
        else generate_media_preview(content=content, media_type=media_type)
    )
    if preview.width is not None and preview.height is not None:
        measurements['pixels'] = preview.width * preview.height
    return {
        'decoderName': decoder_name,
        'decoderVersion': decoder_version,
        'observedMediaType': media_type,
        'measurements': measurements,
        'preview': {
            'mediaType': preview.media_type,
            'sha256': preview.sha256,
            'byteSize': len(preview.content),
            'width': preview.width,
            'height': preview.height,
        },
        'previewBase64': base64.b64encode(preview.content).decode('ascii'),
    }


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ALLOWED_TYPES:
        return 64
    content = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    try:
        result = decode(content, sys.argv[1])
    except Exception as exc:
        sys.stderr.buffer.write(decoder_diagnostic(exc))
        return 66
    if (
        hashlib.sha256(base64.b64decode(result['previewBase64'])).hexdigest()
        != result['preview']['sha256']
    ):
        return 67
    sys.stdout.write(json.dumps(result, sort_keys=True, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

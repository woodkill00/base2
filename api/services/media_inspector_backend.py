"""Backend selection by exact immutable image profile, not upload metadata."""
from pathlib import Path
import json

BACKEND_LOCK = Path('/usr/local/share/base2/media-inspector-alpine.lock.json')


def selected_backend(path: Path = BACKEND_LOCK) -> str:
    # Only the immutable local image lock can select a probe, never the request.
    try:
        with path.open('rb') as f:
            raw = f.read(64 * 1024 + 1)
    except FileNotFoundError:
        return 'ffprobe'
    if len(raw) > 64 * 1024:
        raise ValueError('media_backend_lock_invalid')
    lock = json.loads(raw)
    if type(lock) is not dict:
        raise ValueError('media_backend_lock_invalid')
    if 'mediaInfo' not in lock:
        if lock.get('schemaVersion') != 3:
            raise ValueError('media_backend_lock_invalid')
        return 'ffprobe'
    if (
        lock.get('schemaVersion') != 4 or 'ffmpeg' in lock
        or lock.get('platform') != 'linux/amd64' or lock.get('release') != '3.25.1'
        or lock.get('mediaInfo') != {
            'name': 'libmediainfo', 'version': '26.10-r1',
            'libraryPath': '/usr/lib/libmediainfo.so.0',
            'librarySha256': '51790f10e1d42ee58e291b6ad45469635bac5b4d9f3ca669c9e9b2c1edd4b159',
        }
    ):
        raise ValueError('media_backend_lock_invalid')
    return 'mediainfo'

_DIAGNOSTIC_PREFIX = b'base2-media-decoder:'
_DIAGNOSTICS = frozenset({
    'media_backend_lock_invalid',
    'media_decoder_native_io', 'media_decoder_native_text', 'media_decoder_unclassified',
    'media_ogg_native_timeline_not_qualified',
    'ogg_native_library_identity', 'ogg_native_library_unavailable',
    'media_audio_flac_library_identity', 'media_audio_flac_library_unavailable',
    'media_audio_flac_unavailable', 'media_audio_flac_initialization', 'media_audio_flac_decode_incomplete',
    'media_audio_flac_input_budget', 'media_audio_flac_limit_invalid',
    'media_audio_flac_topology_unqualified', 'media_audio_flac_streaminfo_mismatch',
    'media_video_timeline_missing',
    'media_webm_timeline_budget', 'media_webm_timeline_helper', 'media_webm_structure_incomplete',
    'media_webm_timeline_unqualified', 'media_webm_timeline_receipt_invalid', 'media_webm_timeline_disagreement',
    'media_audio_independent_verifier_failed', 'media_audio_independent_verifier_budget',
    'media_audio_independent_verifier_contract', 'media_audio_topology_unqualified',
    'media_audio_independent_measurement_mismatch', 'media_duration_limit_exceeded',
    'media_audio_opus_head_unqualified', 'media_audio_opus_library_identity',
    'media_audio_opus_library_unavailable', 'media_audio_opus_decoded_count_mismatch',
    'media_audio_opus_decode_error', 'media_audio_opus_call_budget', 'media_audio_opus_deadline', 'media_audio_opus_cpu_budget',
    'media_audio_opus_byte_budget', 'media_audio_opus_count_unqualified',
    'media_audio_opus_open_failed', 'media_audio_opus_structure_mismatch',
    'media_audio_opus_cap_invalid', 'media_audio_opus_topology_unqualified',
    'media_mp3_timeline_disagreement',
    'mediainfo_library_digest', 'mediainfo_version', 'mediainfo_handle',
    'mediainfo_unrecognized', 'mediainfo_field_length', 'mediainfo_numeric_field',
    'mediainfo_input_invalid', 'mediainfo_type_mismatch', 'mediainfo_stream_shape',
    'mediainfo_missing_audio', 'mediainfo_missing_video', 'mediainfo_deadline',
    'mediainfo_read_budget', 'mediainfo_seek', 'mediainfo_step',
    'mediainfo_iteration_budget', 'mediainfo_dimensions_limit', 'mediainfo_duration_limit',
    'mp3_timeline_input', 'mp3_unsupported_id3', 'mp3_incomplete_id3',
    'mp3_incomplete_or_frame_limit', 'mp3_unrecognized_frame',
    'mp3_incomplete_frame', 'mp3_duration_limit', 'mp3_entire_stream_unproven',
})


def decoder_diagnostic(exc: BaseException) -> bytes:
    code = str(exc)
    if code not in _DIAGNOSTICS:
        code = ('media_decoder_native_io' if isinstance(exc, OSError) else
                'media_decoder_native_text' if isinstance(exc, UnicodeError) else
                'media_decoder_unclassified')
    return _DIAGNOSTIC_PREFIX + code.encode('ascii') + b'\n'


def receive_diagnostic(stderr: bytes) -> str | None:
    if not stderr.startswith(_DIAGNOSTIC_PREFIX) or not stderr.endswith(b'\n') or len(stderr) > 128:
        return None
    code = stderr[len(_DIAGNOSTIC_PREFIX):-1].decode('ascii', 'replace')
    return code if code in _DIAGNOSTICS else None

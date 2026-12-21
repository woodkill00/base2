"""Bounded native audio check in the exact MediaInfo production image."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import resource
import sys

from media_inspector_webm_void_control import native_report

from api.services.media_inspector_backend import decoder_diagnostic, receive_diagnostic, selected_backend
from api.services.media_inspector_mediainfo import observe
from api.services.media_inspector_ogg_structure import native_ogg_checksum
from api.services.media_inspector_flac import certify_flac
from api.services.media_inspector_opus import certify_opus
from api.services.media_inspector_vorbis import certify_vorbis

OPUS_LARGE_ARCHIVE = 'opus-large-chain.ogg.gz'
OPUS_LARGE_ARCHIVE_BYTES = 75_696
OPUS_LARGE_ARCHIVE_SHA256 = '57fe244b8eb411121bf2e8a78f46694fce65a4a107d72fa44d191eb5a3c79799'

FIXTURES = (
    ('flac-ogg-single.ogg', 12181, '21fbf8435bc4612eb03efa34b12fb5c60a360c15fd6dd22316029b3723f074f4', 700, certify_flac),
    ('opus-eos.ogg', 5727, '1cb0637af7b6541a68961caf6b8663cfc5e64495bf318370b2c8efc9ab7ce8f1', 700, certify_opus),
    ('vorbis-eos.ogg', 5016, 'dc4a8ad1fc0ad71e89250e31c0efcc6b8262ee582d4c9d99842d13f99da7bc95', 700, certify_vorbis),
    ('vorbis-mixed-rate-chain.ogg', 8784, '95266d11ac95f224738c3cb314f436eb777dd51e6637c6b15f4e95da2e34ae21', 900, certify_vorbis),
    (OPUS_LARGE_ARCHIVE, 6_942_212, '4111ad850663dc8f97dbf75b88704bb310d1d5def87899c9cdf42abc9c9e94e8',
     230_000, certify_opus),
)


def _fixture_bytes(root, name, size):
    if name != OPUS_LARGE_ARCHIVE:
        with (root / name).open('rb') as f:
            return f.read(size + 1)
    # Immutable test-only archive. Check gzip bytes before native decompression,
    # then cap the expansion and verify the media bytes at the normal call site.
    with (root / name).open('rb') as f:
        packed = f.read(OPUS_LARGE_ARCHIVE_BYTES + 1)
    assert len(packed) == OPUS_LARGE_ARCHIVE_BYTES
    assert hashlib.sha256(packed).hexdigest() == OPUS_LARGE_ARCHIVE_SHA256
    with gzip.GzipFile(fileobj=io.BytesIO(packed), mode='rb') as gz:
        return gz.read(size + 1)


def _duration_limit_evidence(decoder, data, cap_ms, checksum):
    expected_error = 'media_duration_limit_exceeded'
    try:
        decoder(data, cap_ms=cap_ms, checksum=checksum)
    except ValueError as exc:
        actual_error = str(exc)
        if actual_error != expected_error:
            raise
    else:
        raise ValueError('media_audio_independent_measurement_mismatch')
    return {'capMs': cap_ms, 'expectedError': expected_error, 'actualError': actual_error,
            'status': 'passed'}


def main() -> int:
    # The helper rejects PID 1 as its parent before installing its death signal.
    # Docker --init keeps the test Python process out of PID 1, like the real worker.
    if os.getpid() == 1:
        print(json.dumps({'status': 'failed', 'stage': 'container-init',
                          'error': 'native_audio_trial_requires_docker_init'}, sort_keys=True))
        return 1
    assert os.geteuid() == os.getegid() == 65534
    assert selected_backend() == 'mediainfo'
    for key, n in ((resource.RLIMIT_CPU, 10), (resource.RLIMIT_AS, 512 * 1024**2),
                   (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_CORE, 0),
                   (resource.RLIMIT_FSIZE, 15 * 1024**2)):
        resource.setrlimit(key, (n, n))
    root = Path('/media-info-fixtures/audio-admission')
    records = []
    failures = False
    for name, size, digest, expected, decoder in FIXTURES:
        stage = 'input-pins'
        try:
            data = _fixture_bytes(root, name, size)
            assert len(data) == size and hashlib.sha256(data).hexdigest() == digest
            stage = 'mediainfo'
            observed = observe(data, 'audio/ogg')
            stage = 'pinned-native-ogg-integrity'
            checksum = native_ogg_checksum()
            stage = 'independent-native-timeline'
            verified = decoder(data, checksum=checksum)
            if verified != expected:
                raise ValueError('media_audio_independent_measurement_mismatch')
            stage = 'over-limit-negative'
            negative = _duration_limit_evidence(decoder, data, expected - 1, checksum)
            record = {'fixture': name, 'mediainfoMs': observed.duration_milliseconds,
                      'verifiedMs': int(verified), 'status': 'passed'}
            if name == OPUS_LARGE_ARCHIVE:
                record.update(expectedVerifiedMs=expected, durationLimit=negative,
                              archive={'bytes': OPUS_LARGE_ARCHIVE_BYTES,
                                       'sha256': OPUS_LARGE_ARCHIVE_SHA256},
                              expanded={'bytes': size, 'sha256': digest})
            records.append(record)
        except Exception as exc:
            records.append({'fixture': name, 'stage': stage,
                            'error': receive_diagnostic(decoder_diagnostic(exc)), 'status': 'failed'})
            failures = True
    webm = native_report(Path('/media-info-fixtures/saved-vp9-no-duration.webm'))
    failures = failures or webm["status"] != "passed"
    print(json.dumps({'status': 'failed' if failures else 'passed', 'fixtures': records,
                      'webmTransport': webm}, sort_keys=True))
    return int(failures)


if __name__ == '__main__':
    sys.exit(main())

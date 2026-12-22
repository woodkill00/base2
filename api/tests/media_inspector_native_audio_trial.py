"""Bounded native audio check in the exact MediaInfo production image."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import resource
import sys
import time

from media_inspector_webm_void_control import native_report

from api.services.media_inspector_backend import decoder_diagnostic, receive_diagnostic, selected_backend
from api.services.media_inspector_mediainfo import observe
from api.services import media_inspector_mediainfo as mediainfo_driver
from api.services.media_inspector_runner import _mediainfo_measurements
from api.services import media_inspector_webm as webm_timeline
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


WEBM_PAIR_FIXTURE = 'saved-vp8-opus-no-duration.webm'
WEBM_PAIR_BYTES = 92_952
WEBM_PAIR_SHA256 = '2c3715c91dbcc88771b00770f411cf680116cc1ccc2170f8ce29f3991ee7fbe0'


def _saved_webm_pair_report():
    record = {'fixture': WEBM_PAIR_FIXTURE, 'status': 'failed'}
    stage = 'input-pins'
    try:
        data = _fixture_bytes(Path('/media-info-fixtures'), WEBM_PAIR_FIXTURE, WEBM_PAIR_BYTES)
        if len(data) != WEBM_PAIR_BYTES or hashlib.sha256(data).hexdigest() != WEBM_PAIR_SHA256:
            raise ValueError('media_webm_fixture_pin')
        stage = 'ordinary-dispatcher'
        # Observe the two real dispatcher calls without changing their inputs,
        # defaults or ordering. A later fast re-read is not fresh after full parse.
        calls = []
        original = mediainfo_driver.observe

        def record_observation(*args, **kwargs):
            info = original(*args, **kwargs)
            calls.append(info)
            return info

        mediainfo_driver.observe = record_observation
        try:
            measurements, version = _mediainfo_measurements(data, 'video/webm')
        finally:
            mediainfo_driver.observe = original
        if version != '26.10' or measurements != {'durationSeconds': 2.508, 'streams': 2, 'pixels': 76800}:
            raise ValueError('media_webm_fixture_dispatcher')
        if ([x.duration_milliseconds for x in calls] != [None, 2500]
                or any((x.stream_count, x.width, x.height) != (2, 320, 240) for x in calls)):
            raise ValueError('media_webm_fixture_mediainfo')
        full = calls[1]
        stage = 'independent-measurements'
        deadline = time.monotonic() + 6
        pcm = webm_timeline._saved_pair_measure(data, deadline=deadline)
        native = webm_timeline._saved_pair_native(data, deadline=deadline)
        if pcm != (2_508_000_000, 25, 126, 320, 240, 2_500_000_000) or native != pcm[:5]:
            raise ValueError('media_webm_fixture_independent_measurements')
        stage = 'truncated-final-cluster'
        trimmed = data[:-1]
        for reader, expected in ((webm_timeline._saved_pair_measure, 'length_or_budget'),
                                 (webm_timeline._saved_pair_native, 'media_webm_structure_incomplete')):
            try:
                reader(trimmed, deadline=deadline)
            except ValueError as exc:
                if str(exc) != expected:
                    raise
            else:
                raise ValueError('media_webm_fixture_truncation_unexpected_acceptance')
        return dict(record, status='passed', bytes=len(data), sha256=WEBM_PAIR_SHA256,
                    mediainfoFastDurationMissing=calls[0].duration_milliseconds is None,
                    mediainfoPlaybackMs=int(full.duration_milliseconds), pcmPlaybackNs=int(pcm[5]),
                    pcmMuxNs=pcm[0], nativeMuxNs=native[0], videoFrames=pcm[1], audioPackets=pcm[2],
                    width=full.width, height=full.height, streams=full.stream_count,
                    truncated={'pcm': 'length_or_budget', 'native': 'media_webm_structure_incomplete'})
    except (ValueError, OSError, AssertionError) as exc:
        return dict(record, stage=stage, error=receive_diagnostic(decoder_diagnostic(exc)))


def _assert_opus_batch_contract():
    # Execute the actual pinned helper in the exact native-image trial.
    # Small callback regressions check the native loop without another media fixture.
    import ctypes as c
    from api.services import media_inspector_opus as opus
    frames = (c.c_float * opus.FRAMES)()
    Read = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p, c.c_int, c.POINTER(c.c_int))
    Tell = c.CFUNCTYPE(c.c_int64, c.c_void_p)

    def scenario(pieces, expected, told, budget, want=None, **kw):
        source, reads, invalid_capacity = iter(pieces), [], []

        @Read
        def read(handle, pcm, capacity, link):
            if capacity != opus.FRAMES:
                invalid_capacity.append(capacity)
                return -1
            got, logical = next(source, (-99, -1))
            reads.append(got)
            link[0] = logical
            return got

        @Tell
        def tell(handle):
            return told

        try:
            verified = opus._decode_batches(7, read, tell, frames, expected,
                                             call_budget=budget, **kw)
        except opus.OpusTimelineError as exc:
            assert want is not None and str(exc) == want, (str(exc), want)
        else:
            assert want is None and verified == expected, (verified, want)
        assert not invalid_capacity
        return reads

    mismatch = 'media_audio_opus_decoded_count_mismatch'
    assert len(scenario([(120, 0)] * 257 + [(0, -1)], 30840, 30840, 258)) == 258
    scenario([(480, 0), (0, -1)], 480, 479, 2, mismatch)
    scenario([(-3, -1)], 480, 0, 2, 'media_audio_opus_decode_error')
    scenario([(5761, 0)], 5761, 5761, 2, mismatch)
    scenario([(480, 1)], 480, 480, 2, mismatch)
    scenario([(480, 0)], 480, 480, 1, 'media_audio_opus_call_budget')
    scenario([(0, -1)], 480, 0, 2, mismatch)
    assert not scenario([], 480, 0, 2, 'media_audio_opus_cpu_budget',
                        cpu_deadline=time.process_time()-1)
    assert not scenario([], 480, 0, 2, 'media_audio_opus_deadline',
                        deadline=time.monotonic()-1)
    assert not scenario([], 480, 0, opus.MAX_OPUS_BYTES//2+2, 'media_audio_opus_call_budget')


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
    try:
        _assert_opus_batch_contract()
    except Exception as exc:
        print(json.dumps({'status': 'failed', 'stage': 'opus-native-batch-contract',
                          'error': receive_diagnostic(decoder_diagnostic(exc))}, sort_keys=True))
        return 1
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
            record: dict[str, object] = {'fixture': name, 'mediainfoMs': observed.duration_milliseconds,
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
    webm_pair = _saved_webm_pair_report()
    failures = failures or webm["status"] != "passed" or webm_pair["status"] != "passed"
    print(json.dumps({'status': 'failed' if failures else 'passed', 'fixtures': records,
                      'webmTransport': webm, 'webmSavedPair': webm_pair}, sort_keys=True))
    return int(failures)


if __name__ == '__main__':
    sys.exit(main())

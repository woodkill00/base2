"""Unmocked E2E acceptance for the hardened media-inspector supervisor."""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from api.services.media_inspector_backend import receive_diagnostic, selected_backend
from uuid import UUID

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from api.services import media_inspector_client as inspector_client
from api.services.media_inspector_client import (
    MAX_SOURCE_BYTES,
    MediaInspectorClientError,
    inspect_media_via_spool,
)
from api.services.media_inspector_service import (
    CLAM_VERSION,
    SCANNER_ADDRESS_SPACE_BYTES,
    _fixed_run,
    _scanner_health,
)


PNG_1X1 = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
)
EICAR = b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'
SPOOL_ROOT = '/var/lib/base2/media-inspector'
BUILD_IDENTITY = 'base2-media-inspector:' + 'b' * 64


def _ffmpeg(*arguments: str) -> bytes:
    completed = subprocess.run(
        ['/usr/bin/ffmpeg', '-hide_banner', '-loglevel', 'error', *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
        check=False,
        shell=False,
        close_fds=True,
        env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': '/nonexistent'},
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout
    return completed.stdout




_MEDIAINFO_FIXTURES = (
    ("video/mp4", "rot90-synthetic.mp4", 1793,
     '41a5dfdcd8e16d71c89fc78e03a6c00344018ce980bf62b98e56635db9bc7c21', None, None),
    ("video/webm", "vp9-synthetic.webm", 1821,
     '63a9c2e7a6aa0470942c20803508571e9750fe32bb52c0a8d3c54230f5d0364c', "webm-vp9-synthetic", 0.6),
    ("video/webm", "saved-vp8-opus-no-duration.webm", 92_952,
     "2c3715c91dbcc88771b00770f411cf680116cc1ccc2170f8ce29f3991ee7fbe0", "webm-saved-vp8-opus", 2.508),
    ("video/webm", "saved-vp9-no-duration.webm", 1737,
     "1355b8bb614bd282184fd2841cfbe1e6cedfbab79469973b6fbb18a02da789c4", "webm-saved-vp9", 0.6),
    ("audio/mpeg", "audio-admission/cbr-info.mp3", 6164,
     'cb320b5d8612ac42f88f1b97606223bf99d313be58856110cb69e9adab223e50', "mp3-cbr-bounded", None),
    ("audio/mpeg", "audio-admission/vbr-xing-tag.mp3", 3875,
     '3044f43944581c7a271b6c88bdeee5746c1db9ea443876aa03d0e4c361561e39', "mp3-vbr-bounded", None),
    ("audio/ogg", "audio-admission/flac-ogg-single.ogg", 12181,
     "21fbf8435bc4612eb03efa34b12fb5c60a360c15fd6dd22316029b3723f074f4", "ogg-flac-single", 0.7),
    ("audio/ogg", "audio-admission/opus-85s-large.ogg.gz", 2784526,
     "24428b4af75fddfdec0de8e05635f1ed3582bc634f7db65ff53445e6f624d653", "ogg-opus-large", 85.0),
    ("audio/ogg", "audio-admission/opus-eos.ogg", 5727,
     '1cb0637af7b6541a68961caf6b8663cfc5e64495bf318370b2c8efc9ab7ce8f1', "ogg-opus-single", 0.7),
    ("audio/ogg", "audio-admission/vorbis-mixed-rate-chain.ogg", 8784,
     '95266d11ac95f224738c3cb314f436eb777dd51e6637c6b15f4e95da2e34ae21', "ogg-vorbis-chain", 0.9),
    ("audio/ogg", "audio-admission/vorbis-eos.ogg", 5016,
     'dc4a8ad1fc0ad71e89250e31c0efcc6b8262ee582d4c9d99842d13f99da7bc95', "ogg-vorbis-single", 0.7),
)


def _mediainfo_fixtures() -> list[tuple[str, bytes, str | None, float | None]]:
    root = Path('/media-info-fixtures')
    out = []
    for mime, name, size, digest, case, duration in _MEDIAINFO_FIXTURES:
        if name == 'audio-admission/opus-85s-large.ogg.gz':
            with (root / name).open('rb') as stream:
                packed = stream.read(85664)
            assert len(packed) == 85663 and hashlib.sha256(packed).hexdigest() == '814c089aca8d7f6b05cc4faea4b4d9f0a5fc25fcabb4ce6507ef23609b29658f', name
            with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
                content = stream.read(size + 1)
        else:
            with (root / name).open('rb') as stream:
                content = stream.read(size + 1)
        assert len(content) == size and hashlib.sha256(content).hexdigest() == digest, name
        out.append((mime, content, case, duration))
    return out


def _fixtures(*, mediainfo: bool = False) -> list[tuple[str, bytes, str | None, float | None]]:
    pdf_output = base64.b64decode('JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9Db3VudCAxIC9LaWRzIFszIDAgUl0gPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA3MiA3Ml0gL1Jlc291cmNlcyA8PCA+PiA+PgplbmRvYmoKeHJlZgowIDQKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDExNSAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDQgL1Jvb3QgMSAwIFIgPj4Kc3RhcnR4cmVmCjIwMQolJUVPRgo=')
    large_png = PNG_1X1 + b'\0' * (8 * 1024 * 1024 - len(PNG_1X1))
    if mediainfo:
        return [('image/png', large_png, None, None), ('application/pdf', pdf_output, None, None),
                *_mediainfo_fixtures()]
    audio = _ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'sine=frequency=440:duration=0.1',
        '-c:a',
        'libvorbis',
        '-f',
        'ogg',
        'pipe:1',
    )
    video = _ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=black:size=16x16:duration=0.1',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-movflags',
        'frag_keyframe+empty_moov',
        '-f',
        'mp4',
        'pipe:1',
    )
    return [
        ('image/png', large_png, None, None),
        ('application/pdf', pdf_output, None, None),
        ('audio/ogg', audio, None, None),
        ('video/mp4', video, None, None),
    ]


_MEDIAINFO_SIGNED_MP4_BOUNDARY = (
    (26214399, '7af5736b52306d6d4b823cfc7300a953e37a55faec72550a3f1c43101fb7c0e8'),
    (26214400, 'eb4724089f6326f55f5dc6c0a593ac97b50afd5cfede37b76b03a025b6fa5d08'),
)


def _signed_boundary_mp4(source: bytes, size: int, expected_sha256: str) -> bytes:
    # The bytes encode the same short video. A finite top-level free atom
    # exercises the real size boundary without committing large binaries.
    if len(source) != 1793 or hashlib.sha256(source).hexdigest() != (
        '41a5dfdcd8e16d71c89fc78e03a6c00344018ce980bf62b98e56635db9bc7c21'
    ) or (size, expected_sha256) not in _MEDIAINFO_SIGNED_MP4_BOUNDARY:
        raise AssertionError('media_signed_boundary_fixture_identity')
    atom_size = size - len(source)
    data = source + atom_size.to_bytes(4, 'big') + b'free' + bytes(atom_size - 8)
    if len(data) != size or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise AssertionError('media_signed_boundary_fixture_output')
    return data


def _inspect(
    content: bytes,
    media_type: str,
    verify_key: str,
    sequence: int,
    observed_at: datetime,
):
    return inspect_media_via_spool(
        content=content,
        expected_sha256=hashlib.sha256(content).hexdigest(),
        media_type=media_type,
        asset_id=UUID(int=sequence),
        object_version=1,
        observed_at=observed_at,
        spool_root=SPOOL_ROOT,
        encoded_verify_key=verify_key,
        timeout_seconds=60,
    )


def _verified_saved_webm_preview(result) -> dict[str, int]:
    # The decoder measures source geometry (320x240 in the native fixture),
    # but decode() uses the emitted preview geometry for signed receipt pixels.
    preview = result.preview
    assert preview.media_type == 'image/png', 'media_signed_webm_preview_type'
    assert (preview.width, preview.height) == (640, 360), 'media_signed_webm_preview_geometry'
    header = preview.content[:24]
    assert (header[:16] == b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR'
            and int.from_bytes(header[16:20], 'big') == preview.width
            and int.from_bytes(header[20:24], 'big') == preview.height), 'media_signed_webm_preview_header'
    pixels = result.measurements.get('pixels')
    assert type(pixels) is int and pixels == preview.width * preview.height, 'media_signed_webm_preview_pixels'
    return {'pixels': pixels, 'previewWidth': preview.width, 'previewHeight': preview.height}


def main() -> int:
    assert os.listdir('/sys/class/net') == ['lo']
    try:
        open('/root/media-inspector-write-probe', 'wb').close()
    except OSError:
        pass
    else:
        raise AssertionError('container root filesystem is writable')
    spool = os.statvfs(SPOOL_ROOT)
    spool_capacity = spool.f_blocks * spool.f_frsize
    assert MAX_SOURCE_BYTES + 16 * 1024 * 1024 <= spool_capacity <= 128 * 1024 * 1024
    memory_limit = int(Path('/sys/fs/cgroup/memory.max').read_text(encoding='ascii'))
    assert memory_limit == 1536 * 1024 * 1024
    assert memory_limit > SCANNER_ADDRESS_SPACE_BYTES

    identity = _fixed_run(
        ['/usr/bin/clamscan', '--database=/var/lib/clamav', '--version'],
        timeout=5,
        maximum_output=4096,
        scanner_memory=True,
    )
    assert identity.returncode == 0
    match = CLAM_VERSION.fullmatch(identity.stdout.decode('ascii').strip())
    assert match is not None
    definitions_at = parsedate_to_datetime(match.group(3)).astimezone(UTC)
    reference_now = definitions_at + timedelta(hours=1)
    reference_epoch = str(int(reference_now.timestamp()))

    class AcceptanceDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return reference_now if tz is not None else reference_now.replace(tzinfo=None)

    # This process is the networkless historical-image acceptance only. The
    # production client module and runtime profiles retain their real clock.
    setattr(inspector_client, "datetime", AcceptanceDateTime)  # noqa: B010 - test-only clock
    health = _scanner_health(now=lambda: reference_now)
    assert health['engine'] == 'clamav' and health['version'] == '1.5.5'
    assert health['definitionsVersion'].isdigit() and health['definitionsAt'].endswith('Z')
    health_process = subprocess.run(
        [
            sys.executable,
            '/app/api/tests/media_inspector_acceptance_entrypoint.py',
            '--reference-epoch',
            reference_epoch,
            '--healthcheck',
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=10,
        check=False,
        close_fds=True,
    )
    assert health_process.returncode == 0, health_process.stderr

    seed = b'k' * 32
    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    signing_key = base64.urlsafe_b64encode(seed).decode('ascii')
    verify_key = base64.urlsafe_b64encode(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode('ascii')
    os.environ['MEDIA_INSPECTOR_SIGNING_KEY'] = signing_key
    supervisor_env = {
        **os.environ,
        'MEDIA_INSPECTOR_SIGNING_KEY': signing_key,
        'MEDIA_INSPECTOR_BUILD_IDENTITY': BUILD_IDENTITY,
        'MEDIA_INSPECTOR_SPOOL_ROOT': SPOOL_ROOT,
        'MEDIA_INSPECTOR_SPOOL_PRODUCER_UID': '0',
        'MEDIA_INSPECTOR_SPOOL_PRODUCER_GID': '0',
    }
    supervisor = subprocess.Popen(
        [
            sys.executable,
            '/app/api/tests/media_inspector_acceptance_entrypoint.py',
            '--reference-epoch',
            reference_epoch,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        close_fds=True,
        env=supervisor_env,
    )
    signing_probe = Path('/tmp/base2-supervisor-signing-key')
    try:
        time.sleep(0.25)
        if supervisor.poll() is not None:
            startup_error = supervisor.stderr.read(4096) if supervisor.stderr is not None else b''
            raise AssertionError(startup_error)
        signing_probe.write_text(signing_key, encoding='ascii')
        signing_probe.chmod(0o600)
        parent_status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
        assert int(parent_status['CapBnd'], 16), 'Isolation test parent has no capabilities to drop'
        child_source = """
import json
import os
import sys

supervisor_pid = int(sys.argv[1])

def denied(path):
    try:
        with open(path, 'rb', buffering=0) as handle:
            handle.read(1)
    except OSError:
        return True
    return False

status = open('/proc/self/status', encoding='ascii').read()
print(json.dumps({
    'uid': os.getuid(),
    'gid': os.getgid(),
    'groups': os.getgroups(),
    'removedCaps': all(f'{key}:\\t0000000000000000' in status for key in ('CapBnd', 'CapInh', 'CapAmb', 'CapPrm')),
    'noNewPrivs': 'NoNewPrivs:\\t1' in status,
    'effectiveCaps': 'CapEff:\\t0000000000000000' in status,
    'hasSigningKey': 'MEDIA_INSPECTOR_SIGNING_KEY' in os.environ,
    'supervisorEnvironmentDenied': denied(f'/proc/{supervisor_pid}/environ'),
    'supervisorMemoryDenied': denied(f'/proc/{supervisor_pid}/mem'),
    'signerFileDenied': denied('/tmp/base2-supervisor-signing-key'),
    'signerThroughSupervisorRootDenied': denied(
        f'/proc/{supervisor_pid}/root/tmp/base2-supervisor-signing-key'
    ),
}))
"""
        child = _fixed_run(
            ['/usr/bin/python', '-c', child_source, str(supervisor.pid)],
            timeout=5,
            maximum_output=4096,
        )
        assert child.returncode == 0, child.stderr
        isolation = json.loads(child.stdout)
        assert isolation == {
            'uid': 65534,
            'gid': 65534,
            'groups': [],
            'removedCaps': True,
            'noNewPrivs': True,
            'effectiveCaps': True,
            'hasSigningKey': False,
            'supervisorEnvironmentDenied': True,
            'supervisorMemoryDenied': True,
            'signerFileDenied': True,
            'signerThroughSupervisorRootDenied': True,
        }
        for name in ('dev-zero-symlink', 'fifo', 'oversized-regular'):
            hostile_job = Path(SPOOL_ROOT) / name
            hostile_job.mkdir(mode=0o700)
            hostile_request = {
                'schemaVersion': 'base2-media-inspection-request-v1',
                'jobId': name,
                'nonce': name,
                'assetId': str(UUID(int=100)),
                'objectVersion': 1,
                'sourceSha256': hashlib.sha256(b'source').hexdigest(),
                'mediaType': 'image/png',
            }
            (hostile_job / 'request.json').write_text(
                json.dumps(hostile_request), encoding='ascii'
            )
            (hostile_job / 'ready').write_bytes(b'1')
            (hostile_job / 'request.json').chmod(0o600)
            (hostile_job / 'ready').chmod(0o600)
            if name == 'dev-zero-symlink':
                (hostile_job / 'content.bin').symlink_to('/dev/zero')
            elif name == 'fifo':
                os.mkfifo(hostile_job / 'content.bin', mode=0o600)
            else:
                with (hostile_job / 'content.bin').open('wb') as stream:
                    stream.truncate(MAX_SOURCE_BYTES + 1)
                (hostile_job / 'content.bin').chmod(0o600)
            deadline = time.monotonic() + 2
            while not (hostile_job / 'failed').is_file() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert (hostile_job / 'failed').read_bytes() == b'media_inspector_request_invalid'
            assert supervisor.poll() is None
        observed = []
        audio_cases = []
        video_cases = {}
        fixture_failures = []
        mediainfo = selected_backend() == 'mediainfo'
        for sequence, (media_type, content, case, duration) in enumerate(_fixtures(mediainfo=mediainfo), start=1):
            try:
                result = _inspect(content, media_type, verify_key, sequence, reference_now)
            except Exception as exc:
                label = case or media_type
                code = str(exc) if isinstance(exc, MediaInspectorClientError) else type(exc).__name__
                fixture_failures.append({'fixture': label, 'error': code[:96]})
                continue
            # Keep independent fixture checks running after a typed assertion
            # failure; the aggregate assertion still fails the required job.
            try:
                assert result.observed_media_type == media_type, 'media_signed_fixture_type'
                assert result.scanner_ref.startswith('clamav:1.5.5-'), 'media_signed_fixture_scanner'
                assert result.result_sha256, 'media_signed_fixture_receipt'
                if mediainfo and media_type.startswith(('audio/', 'video/')):
                    assert result.decoder_ref == 'mediainfo:26.10', 'media_signed_fixture_decoder'
                if case is not None:
                    if duration is None:
                        assert 'durationSeconds' not in result.measurements, 'media_signed_fixture_duration_unexpected'
                    else:
                        assert abs(result.measurements.get('durationSeconds', -1) - duration) < 1e-6, 'media_signed_fixture_duration'
                    if media_type == 'video/webm':
                        count = 2 if case == 'webm-saved-vp8-opus' else 1
                        assert type(result.measurements.get('streams')) is int and result.measurements['streams'] == count, 'media_signed_fixture_streams'
                        verified = {'durationSeconds': result.measurements['durationSeconds'], 'streams': count}
                        if case == 'webm-saved-vp8-opus':
                            verified.update(_verified_saved_webm_preview(result))
                        video_cases[case] = verified
                    else:
                        audio_cases.append(case)
                if not mediainfo or media_type not in observed:
                    observed.append(media_type)
            except AssertionError as exc:
                fixture_failures.append({'fixture': case or media_type, 'error': str(exc)[:96]})

        signed_boundary = []
        if mediainfo:
            path = Path('/media-info-fixtures/rot90-synthetic.mp4')
            with path.open('rb') as boundary_stream:
                source = boundary_stream.read(1794)
            for sequence, (size, digest) in enumerate(_MEDIAINFO_SIGNED_MP4_BOUNDARY, start=110):
                fixture = _signed_boundary_mp4(source, size, digest)
                try:
                    result = _inspect(fixture, 'video/mp4', verify_key, sequence, reference_now)
                    assert result.observed_media_type == 'video/mp4', 'media_signed_boundary_type'
                    assert result.scanner_ref.startswith('clamav:1.5.5-'), 'media_signed_boundary_scanner'
                    assert result.decoder_ref == 'mediainfo:26.10', 'media_signed_boundary_decoder'
                    assert result.result_sha256, 'media_signed_boundary_receipt'
                    signed_boundary.append({'byteSize': size, 'sourceSha256': digest,
                                            'resultSha256': result.result_sha256})
                except (AssertionError, MediaInspectorClientError) as exc:
                    fixture_failures.append({'fixture': f'mp4-signed-bytes-{size}', 'error': str(exc)[:96]})
                finally:
                    del fixture

        try:
            _inspect(EICAR, 'image/png', verify_key, 100, reference_now)
        except MediaInspectorClientError as exc:
            assert str(exc) == 'media_inspection_rejected'
        else:
            raise AssertionError('EICAR was not rejected')

        oversized = b'x' * (MAX_SOURCE_BYTES + 1)
        try:
            _inspect(oversized, 'image/png', verify_key, 101, reference_now)
        except MediaInspectorClientError as exc:
            assert str(exc) == 'media_integrity_failed'
        else:
            raise AssertionError('oversized payload was not rejected before spooling')
        finally:
            del oversized
        if fixture_failures:
            raise AssertionError(json.dumps({'stage': 'signed-spool-fixtures', 'failures': fixture_failures}, sort_keys=True))
    finally:
        signing_probe.unlink(missing_ok=True)
        supervisor.terminate()
        supervisor.wait(timeout=10)
        if supervisor.stderr is not None:
            for line in supervisor.stderr.read(8192).splitlines()[:32]:
                try:
                    record = json.loads(line)
                    if type(record) is not dict or set(record) != {'stage', 'error'} or record['stage'] != 'media-decoder':
                        continue
                    diagnostic = receive_diagnostic(('base2-media-decoder:' + record['error'] + '\n').encode('ascii'))
                    if diagnostic is not None:
                        print(json.dumps({'stage': 'media-decoder', 'error': diagnostic}), file=sys.stderr)
                except (ValueError, TypeError):
                    continue
            supervisor.stderr.close()

    memory_peak = int(Path('/sys/fs/cgroup/memory.peak').read_text(encoding='ascii'))
    assert memory_limit - memory_peak >= 128 * 1024 * 1024
    scanner_resource_evidence = {}
    if mediainfo:
        cgroup = Path('/sys/fs/cgroup')
        swap_limit = int((cgroup / 'memory.swap.max').read_text(encoding='ascii'))
        assert swap_limit == 0, 'media_scanner_swap_limit'
        raw = (cgroup / 'memory.events.local').read_text(encoding='ascii')
        events = {}
        for row in raw.splitlines():
            key, value = row.split()
            assert key not in events and value.isdigit(), 'media_scanner_memory_events'
            events[key] = int(value)
        required = {'max', 'oom', 'oom_kill'}
        assert required <= events.keys(), 'media_scanner_memory_event_missing'
        selected = {key: events[key] for key in sorted(required | ({'oom_group_kill'} & events.keys()))}
        assert all(value == 0 for value in selected.values()), 'media_scanner_memory_event'
        scanner_resource_evidence = {
            'memoryLimitBytes': memory_limit, 'memoryPeakBytes': memory_peak,
            'memoryHeadroomBytes': memory_limit - memory_peak,
            'memorySwapLimitBytes': swap_limit, 'memoryEvents': selected,
            'scannerAddressSpaceBytes': SCANNER_ADDRESS_SPACE_BYTES,
        }

    print(
        json.dumps(
            {
                **({'profile': 'mediainfo', 'audioAdmissionCases': sorted(audio_cases),
                    'audioDurationVerified': True, 'videoAdmissionCases': video_cases,
                    'signedMp4Boundary': signed_boundary,
                     'scannerResourceEvidence': scanner_resource_evidence} if mediainfo else {}),
                'definitionsVersion': health['definitionsVersion'],
                'isolation': isolation,
                'memoryLimitBytes': memory_limit,
                'memoryPeakBytes': memory_peak,
                'observedMediaTypes': observed,
                'scanner': health['version'],
                'signedSpoolE2E': True,
                'spoolCapacityBytes': spool_capacity,
                'status': 'pass',
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

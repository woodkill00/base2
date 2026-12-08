"""Project a closed diagnostic receipt from a private BuildKit plain trace."""
from collections import defaultdict, deque
from pathlib import Path
import argparse
import json
import re

from project_configure_failure import DEPENDENCIES, EARLY, LABEL

RUN = 46754124517
JOB = 143024923406
HEAD = 'f7e1cf0640255ee51962a65a946dae8a3174dca0'
STAMP = re.compile(rb'^20\d{2}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ')
EVENT = re.compile(rb'^#([0-9]{1,4}) (.*)')
FILE = re.compile(rb'^Dockerfile:([1-9][0-9]{0,3})\s*$')
EXIT = re.compile(rb'(?:exit code|exit status):? ([0-9]{1,3})(?!\d)')
COMPONENTS = {
    'uavs3d': (b'$UAVS3D_URL', b'/uavs3d'),
    'xeve': (b'$XEVE_URL', b'xeve.tar'),
    'xevd': (b'$XEVD_URL', b'xevd.tar'),
    'libvpl': (b'$LIBVPL_URL', b'libvpl.tar', b'$VPL_URL'),
    'libjxl': (b'$LIBJXL_URL', b'libjxl.tar', b'base2-jpeg-xl-layer.sh'),
    'x265': (b'$X265_URL', b'x265.tar'),
    'xavs2': (b'$XAVS2_URL', b'xavs2.tar'),
    'vvenc': (b'$VVENC_URL', b'vvenc.tar', b'$LIBVVENC_URL'),
    'mpp': (b'$ROCKCHIP_MPP_URL', b'$MPP_URL', b'mpp.tar'),
    'dav1d': (b'$DAV1D_URL', b'dav1d.tar'),
    'libvmaf': (b'$VMAF_URL', b'vmaf.tar'),
    'rav1e': (b'$RAV1E_URL', b'rav1e.tar'),
    'libshine': (b'$LIBSHINE_URL', b'libshine.tar'),
    'liblc3': (b'$LIBLC3_URL', b'liblc3.tar'),
    'libgme': (b'$LIBGME_URL', b'libgme.tar'),
    'libssh': (b'$LIBSSH_URL', b'libssh.tar'),
    'zimg': (b'$ZIMG_URL', b'zimg.tar'),
    'ffmpeg': (b'ffmpeg-9.0.3.tar.xz', b'ffmpeg-9.1.tar.xz', b'./configure --toolchain=hardened'),
    'hardening': (b'RUN /checkelf', b'RUN /checkdupsym'),
}
SIGNATURES = {
    'cmake_legacy_minimum_removed': rb'Compatibility with CMake < 3\.5 has been removed',
    'cmake_configuration': rb'CMake Error',
    'duplicate_symbol': rb'(?i)multiple definition of|duplicate symbol',
    'static_link_symbol_not_found': rb'(?i)undefined reference to|unresolved external symbol',
    'no_disk_space': rb'(?i)No space left on device|ENOSPC',
    'compiler_killed': rb'(?i)fatal error: killed|Killed signal terminated program|out of memory',
    'incompatible_callback_pointer': rb'(?i)(?:passing argument.*incompatible pointer type|incompatible pointer types|\[-Wincompatible-pointer-types\])',
    'xavs2_encoder_callback_2041': rb'encoder\.c:2041:\d+: error:',
    'xavs2_encoder_callback_2150': rb'encoder\.c:2150:\d+: error:',
    'missing_header': rb'(?i)fatal error:.*No such file or directory',
    'missing_pkg_config_dependency': rb'(?i)not found using pkg.config|Package requirements .* were not met|No package .* found',
    'compiler_error': rb'(?i)(?:fatal )?error: (?:conflicting types|implicit declaration|incompatible|too many arguments|too few arguments|invalid conversion|static declaration|undeclared)',
    'known_configure_error': rb'(?i)(?:ERROR: .* (?:not found|version .* required)|C compiler test failed|No C compiler found)',
    'warnings_as_errors': rb'(?i)all warnings being treated as errors|\[-Werror[=\]]',
    'hash_check_failed': rb'(?i)checksum does not match|computed checksum did NOT match|FAILED open or read',
    'tls_or_network_transfer': rb'(?i)could not resolve host|failed to connect|connection timed out|certificate verification failed|unexpected EOF',
    'forbidden_elf_header': rb'(?i)ELF executable|unexpected interpreter|execstack|GNU_STACK',
    'failed_write': rb'(?i)failed to (?:copy|write|export)|write error',
}
PATTERNS = {label: re.compile(pattern) for label, pattern in SIGNATURES.items()}


def project(lines, *, run=RUN, head=HEAD, job=JOB, result=None):
    command = {}
    hints = defaultdict(set)
    failed = deque(maxlen=8)
    location = deque(maxlen=4)
    exits = {}
    configure_fatal = {}
    configure_ok = set()
    jxl_phases = defaultdict(dict)
    link_phases = defaultdict(dict)
    allowed_reasons = {*EARLY.values(), 'pkg_config_dependency_missing',
                       'required_dependency_missing', 'unclassified', 'console_too_large'}
    marker = re.compile(rb'^[0-9.]+ ' + LABEL.encode() +
                        rb' reason=([a-z_]{1,40}) dependency=([a-z0-9_.-]{1,48})$')
    jxl_marker = re.compile(rb'^[0-9.]+ BASE2_JXL_PHASE ([a-z0-9-]{1,40}) (started|passed|failed)(?: exit=([0-9]{1,3}))?$')
    jxl_sources = {'libjxl', 'testdata', 'brotli', 'googletest', 'highway', 'sjpeg', 'zlib', 'libpng', 'libjpeg-turbo'}
    jxl_allowed = {'system-lcms-version', 'configure', 'build', 'install', 'static-libraries'} | {
        f'{source}-{phase}' for source in jxl_sources for phase in ('download', 'checksum', 'extract')
    }
    link_marker = re.compile(rb'^[0-9.]+ BASE2_LINK_PHASE (jpeg-xl-metadata|ffmpeg-receipt|ffprobe-receipt|origin-ledger-present) (started|passed|failed)(?: exit=([0-9]{1,3}))?$')
    for raw in lines:
        if len(raw) > 65536:
            continue
        line = STAMP.sub(b'', raw, count=1).strip()
        m = EVENT.fullmatch(line)
        if not m:
            if p := FILE.fullmatch(line):
                location.append(int(p[1]))
            continue
        step, body = int(m[1]), m[2]
        if link_match := link_marker.fullmatch(body):
            phase, status, code = link_match.groups()
            phase = phase.decode('ascii')
            valid_exit = 0 < int(code) <= 255 if code else False
            if (status == b'failed' and valid_exit) or (status != b'failed' and not code):
                previous = link_phases[step].get(phase)
                if previous is None or previous['status'] == 'started':
                    link_phases[step][phase] = {'status': status.decode('ascii'), 'exitCode': int(code) if code else None}
        if phase_match := jxl_marker.fullmatch(body):
            phase, status, code = phase_match.groups()
            phase = phase.decode('ascii')
            valid_exit = 0 < int(code) <= 255 if code else False
            if phase in jxl_allowed and ((status == b'failed' and valid_exit) or (status != b'failed' and not code)):
                previous = jxl_phases[step].get(phase)
                if previous is None or previous['status'] == 'started':
                    jxl_phases[step][phase] = {'status': status.decode('ascii'), 'exitCode': int(code) if code else None}
        if note := marker.fullmatch(body):
            reason, dep = (part.decode('ascii') for part in note.groups())
            if reason in allowed_reasons and (dep in DEPENDENCIES or dep == 'none'):
                configure_fatal[step] = {'reason': reason, 'requiredDependency': dep}
        if re.fullmatch(rb'[0-9.]+ BASE2_FFMPEG_CONFIGURE_OK', body):
            configure_ok.add(step)
        if (body.startswith(b'[') and b'] RUN ' in body) or body.startswith(b'ERROR: process '):
            command[step] = set(command.get(step, ())) | {
                label for label, needles in COMPONENTS.items() if any(n in body for n in needles)
            }
        if body.startswith(b'ERROR: ') and b'CANCELED' not in body:
            failed.append(step)
            hit = EXIT.search(body)
            if hit:
                exits[step] = int(hit[1])
        else:
            hints[step].update(label for label, p in PATTERNS.items() if p.search(body))
    steps = []
    for step in dict.fromkeys(failed):
        steps.append({
            'vertex': step,
            'candidateComponents': sorted(command.get(step, ())),
            'diagnosticHints': sorted(hints.get(step, ())),
            'exitCode': exits.get(step),
            **({'configure': configure_fatal[step]} if step in configure_fatal else {}),
            **({'configurePassed': True} if step in configure_ok else {}),
            **({'jpegXlPhases': jxl_phases[step]} if jxl_phases.get(step) else {}),
            **({'linkPhases': link_phases[step]} if link_phases.get(step) else {}),
        })
    return {'run': run, 'job': job, 'sourceCommit': head, 'exitCode': result, 'failedVertices': steps,
            'dockerfileLineNumbers': sorted(set(location)), 'status': 'classified' if steps else 'compiler_vertex_unavailable'}


def bounded_lines(path):
    with Path(path).open('rb') as source:
        while chunk := source.readline(65537):
            if len(chunk) > 65536:
                while not chunk.endswith(b'\n') and (chunk := source.readline(65537)):
                    pass
                continue
            yield chunk


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('path', type=Path)
    parser.add_argument('--head', default=HEAD)
    parser.add_argument('--run', type=int, default=RUN)
    parser.add_argument('--exit-code', type=int, default=None)
    args = parser.parse_args()
    if not re.fullmatch('[a-f0-9]{40}', args.head) or not 0 < args.run < 10**20:
        raise SystemExit('invalid build diagnostic identity')
    if args.exit_code is not None and not 1 <= args.exit_code <= 255:
        raise SystemExit('invalid process failure status')
    print(json.dumps(project(bounded_lines(args.path), run=args.run, head=args.head,
                             job=JOB if args.exit_code is None else None, result=args.exit_code),
                     sort_keys=True))

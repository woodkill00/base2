"""Project a closed diagnostic receipt from a private BuildKit plain trace."""
from collections import defaultdict, deque
from pathlib import Path
import argparse
import hashlib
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


def reviewed_apk(path):
    """Return only tokens from the pinned initial builder instruction."""
    if path is None:
        return None
    from parity_validator import LINK_VERIFIED_RECIPES
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as f:
            raw = f.read(1024 * 1024 + 1)
    except OSError:
        return None
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > 1024 * 1024 or digest not in LINK_VERIFIED_RECIPES:
        return None
    # Both reviewed builder recipes start their package layer at Dockerfile:8.
    instruction = raw.split(b'\n', 7)[-1].partition(b'\n\n')[0]
    words = instruction.replace(b'\\\n', b' ').split()
    if words[:5] != [b'RUN', b'apk', b'add', b'--no-cache', b'$APK_OPTS']:
        return None
    pins = {p for p in words if re.fullmatch(rb'[a-z0-9+-]{1,40}=[0-9.]{1,24}-r[0-9]{1,4}', p)}
    return digest, words, pins


class Solver:
    """Accept one contiguous BuildKit apk conflict, with no free-form output."""
    def __init__(self, recipe):
        self.recipe = reviewed_apk(recipe)
        self.vertex = self.pin = None
        self.phase = 'header'

    def event(self, step, body):
        if not self.recipe or self.phase == 'invalid':
            return
        _, words, pins = self.recipe
        header = re.fullmatch(rb'\[builder +2/[1-9]\d{0,2}\] (RUN apk add [ -~]+)', body)
        if header and header[1].split() in (words, words[:4] + words[5:]):
            if self.vertex is not None:
                self.phase = 'invalid'
                return
            self.vertex = step
            self.phase = 'start'
            return
        if self.vertex != step:
            return
        if body.startswith(b'ERROR: '):
            terminal = (body.startswith(b'ERROR: process ') and
                        body.endswith(b'did not complete successfully: exit code: 1'))
            self.phase = 'failed' if self.phase == 'bound' and terminal else 'invalid'
            return
        line = re.fullmatch(rb'[0-9]{1,8}\.[0-9]{1,6} +([ -~]{1,180})', body)
        text = line[1] if line else b''
        if self.phase == 'start':
            if text == b'ERROR: unable to select packages:':
                self.phase = 'package'
            elif body.startswith(b'[') or body.startswith((b'DONE', b'CACHED', b'CANCELED')):
                self.phase = 'invalid'
        elif self.phase == 'package':
            self.package = text
            self.phase = 'constraint'
        elif self.phase == 'constraint':
            match = re.fullmatch(rb'(breaks|required by): +world\[([^\]]+)\]', text)
            if match and match[2] in pins:
                name, version = match[2].split(b'=')
                if ((match[1] == b'breaks' and self.package != name + b'-' + version + b':' and re.fullmatch(
                        re.escape(name) + rb'-[0-9.]{1,24}-r[0-9]{1,4}:', self.package))
                        or (match[1] == b'required by' and self.package == name + b' (no such package):')):
                    self.pin = match[2].decode('ascii')
                    self.phase = 'bound'
                    return
            self.phase = 'invalid'
        else:
            self.phase = 'invalid'


def project(lines, *, run=RUN, head=HEAD, job=JOB, result=None, recipe=None, attempt=None):
    solver = Solver(recipe)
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
            solver.phase = "invalid"
            continue
        line = STAMP.sub(b'', raw, count=1).rstrip(b'\r\n')
        canonical = line == line.strip()
        line = line.strip()
        m = EVENT.fullmatch(line)
        if not m:
            if solver.phase in ('package', 'constraint', 'bound'):
                solver.phase = 'invalid'
            if p := FILE.fullmatch(line):
                location.append(int(p[1]))
            continue
        step, body = int(m[1]), m[2]
        if step:
            if not canonical or m[1] != str(step).encode():
                if step == solver.vertex or b'RUN apk add' in body:
                    solver.phase = 'invalid'
            else:
                solver.event(step, body)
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
                exits.setdefault(step, int(hit[1]))
        else:
            hints[step].update(label for label, p in PATTERNS.items() if p.search(body))
    steps = []
    for step in dict.fromkeys(failed):
        apk = {}
        if (solver.phase == 'failed' and step == solver.vertex and exits.get(step) == 1
                and list(location) == [8] and len(failed) == 1):
            apk = {'packagePin': solver.pin, 'recipeSha256': solver.recipe[0]}
            hints[step].add('apk_solver_rejected_pin')
        configure_reason = configure_fatal.get(step, {}).get('reason')
        phase_failed = any(phase['status'] == 'failed'
                           for phases in (link_phases, jxl_phases)
                           for phase in phases.get(step, {}).values())
        reason = (bool(hints[step]) or phase_failed or
                  configure_reason not in (None, 'unclassified', 'console_too_large'))
        steps.append({
            'reasonRetained': reason,
            **apk,
            'vertex': step,
            'candidateComponents': sorted(command.get(step, ())),
            'diagnosticHints': sorted(hints.get(step, ())),
            'exitCode': exits.get(step),
            **({'configure': configure_fatal[step]} if step in configure_fatal else {}),
            **({'configurePassed': True} if step in configure_ok else {}),
            **({'jpegXlPhases': jxl_phases[step]} if jxl_phases.get(step) else {}),
            **({'linkPhases': link_phases[step]} if link_phases.get(step) else {}),
        })
    status = 'compiler_vertex_unavailable'
    if steps:
        status = 'classified' if all(s['reasonRetained'] for s in steps) else 'located_unclassified'
    return {'run': run, 'attempt': attempt, 'job': job, 'sourceCommit': head, 'exitCode': result, 'failedVertices': steps,
            'dockerfileLineNumbers': sorted(set(location)), 'status': status}


def bounded_lines(path):
    with Path(path).open('rb') as source:
        while chunk := source.readline(65537):
            if len(chunk) > 65536:
                oversized = chunk
                while not chunk.endswith(b'\n') and (chunk := source.readline(65537)):
                    pass
                yield oversized
                continue
            yield chunk


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('path', type=Path)
    parser.add_argument('--recipe', type=Path)
    parser.add_argument('--attempt', type=int)
    parser.add_argument('--head', default=HEAD)
    parser.add_argument('--run', type=int, default=RUN)
    parser.add_argument('--diagnostics-failed', action='store_true')
    parser.add_argument('--exit-code', type=int, default=None)
    args = parser.parse_args()
    if not re.fullmatch('[a-f0-9]{40}', args.head) or not 0 < args.run < 10**20:
        raise SystemExit('invalid build diagnostic identity')
    if args.attempt is not None and not 1 <= args.attempt <= 999:
        raise SystemExit('invalid attempt')
    minimum_exit = 0 if args.diagnostics_failed else 1
    if args.exit_code is not None and not minimum_exit <= args.exit_code <= 255:
        raise SystemExit('invalid process failure status')
    print(json.dumps(project(bounded_lines(args.path), run=args.run, head=args.head,
                             recipe=args.recipe, attempt=args.attempt, job=JOB if args.exit_code is None else None, result=args.exit_code),
                     sort_keys=True))

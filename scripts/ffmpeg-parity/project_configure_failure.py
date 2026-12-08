"""Allowlisted diagnostics for the exact signed FFmpeg configure process."""
from pathlib import Path
import argparse
import re

DEPENDENCIES = frozenset("""libfdk-aac fontconfig iconv lcms2 libaom libaribb24 libass libbluray libdav1d libdavs2 libfreetype libfribidi libgme libgsm libharfbuzz libjxl libkvazaar libmodplug libmp3lame libmysofa libopencore-amrnb libopencore-amrwb libopenjpeg libopus librabbitmq librav1e librsvg librtmp librubberband libshine libsnappy libsoxr libspeex libsrt libssh libsvtav1 libtheora libtwolame libuavs3d libvidstab libvmaf libvo-amrwbenc libvorbis libvpl libvpx libvvenc libwebp libx264 libx265 libxavs2 libxevd libxeve libxml2 libxvid libzimg libzmq openssl
    OpenSSL aom aribb24 ass bluray dav1d davs2 freetype2 fribidi gme gsm
    harfbuzz harfbuzz-ft kvazaar libjxl_threads jxl jxl_threads lcms2
    modplug lame mysofa opencore-amrnb opencore-amrwb libopenjp2 openjp2
    opus rabbitmq librabbitmq rav1e librsvg-2.0 rtmp rubberband shine snappy soxr speex
    srt ssh svtav1 SvtAv1Enc theoradec theoraenc twolame uavs3d vidstab vmaf vo-amrwbenc
    vorbis vorbisenc vpl vpx vvenc libvvenc webp libwebpmux webpmux
    x264 x265 xavs2 xevd xeve libxml-2.0 xml2 xvidcore zimg libzmq zmq
""".lower().split())
DEPENDENCY_FAILURE = re.compile(
    rb"^ERROR: ([A-Za-z0-9_.-]{1,48})(?:\s*(?:>=|<=|==|=|>|<)\s*\d+(?:\.\d+){0,5})?"
    rb"(?: not found( using pkg-config)?(?:\.\s*.*)?)$"
)
EARLY = {
    b'C compiler test failed.': 'c_compiler_test',
    b'Unable to create and execute files in ': 'temporary_execution',
    b'Unknown option ': 'unsupported_configure_option',
    b'nasm/yasm not found or too old.': 'assembler_prerequisite',
}
LABEL = 'BASE2_FFMPEG_CONFIGURE_RESULT'


def project(lines):
    found = ('unclassified', 'none')
    for row in lines:
        row = row.rstrip(b'\r\n')
        if len(row) > 4096:
            continue
        dep = DEPENDENCY_FAILURE.fullmatch(row)
        if dep is not None:
            name = dep[1].decode('ascii').lower()
            if name in DEPENDENCIES:
                found = ('pkg_config_dependency_missing' if dep[2] else 'required_dependency_missing', name)
                continue
        for start, reason in EARLY.items():
            if row.startswith(start):
                found = (reason, 'none')
                break
    return found


def self_test():
    assert project([b'error: undefined reference to safe_fixture\n']) == ('unclassified', 'none')
    assert project([b"ERROR: private-token-should-not-be-emitted not found using pkg-config\n"]) == ('unclassified', 'none')
    assert project([b'ERROR: libvpl >= 2.6 not found using pkg-config\n']) == ('pkg_config_dependency_missing', 'libvpl')
    assert project([b'ERROR: OpenSSL not found\n']) == ('required_dependency_missing', 'openssl')
    assert project([b'gcc is unable to create an executable file.\n', b'C compiler test failed.\n']) == ('c_compiler_test', 'none')


def main():
    p=argparse.ArgumentParser()
    p.add_argument('console', type=Path, nargs='?')
    p.add_argument('--self-test', action='store_true')
    args=p.parse_args()
    if args.self_test:
        self_test()
        return
    if args.console is None:
        raise SystemExit(2)
    if args.console.stat().st_size > 16 * 1024 * 1024:
        reason, dep = ('console_too_large', 'none')
    else:
        with args.console.open('rb') as handle:
            reason, dep = project(handle)
    print(f'{LABEL} reason={reason} dependency={dep}')


if __name__ == '__main__':
    main()

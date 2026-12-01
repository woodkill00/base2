"""Rebuild exact Base2 security preflight candidate Dockerfile from pinned upstream repo.

Run in scratch containing a checkout named recipe. This is a staging-only recipe;
no publish/rollout until unchanged media checks, security and feature parity pass.
"""
from pathlib import Path
from subprocess import check_output

pin = '5a8b545e932da0dca1e0a3ba17f648b89848b51b'
c = lambda *args: check_output(['git', '-C', 'recipe', *args], text=True)
assert c('rev-parse','HEAD').strip() == pin
baseline = c('show', f'{pin}:Dockerfile')
text = baseline
bs = ' ' + chr(92) + '\n'

def replace(before, after):
    global text
    assert text.count(before) == 1, before
    text = text.replace(before,after)

ssl = 'openssl-3.5.10.tar.gz'
ff = 'ffmpeg-9.0.3.tar.xz'
sslsha = '809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03'
ffsha = 'ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da'
prefix = '/opt/base2-openssl'
replace('ARG ALPINE_VERSION=alpine:3.20.3\nFROM $ALPINE_VERSION AS builder',
        'FROM --platform=linux/amd64 alpine:3.20.3@sha256:029a752048e32e843bd6defe3841186fb8d19a28dae8ec287f433bb9d6d1ad85 AS builder')
replace('  openssl-dev openssl-libs-static'+bs,'  perl'+bs)

marker = '# linux-headers need by rtmpdump'
prelude = '''# The build-context tarballs must originate from verified release signatures.
# Rechecking exact bytes here avoids substituting an unverified build arg.
'''
prelude += f'COPY verified/{ssl} /base2-verified/{ssl}\n'
prelude += bs.join((
    'RUN set -eux;',
    f"  echo '{sslsha}  /base2-verified/{ssl}' | sha256sum -c -;",
    '  mkdir /base2-openssl-source;',
    f'  tar -xzf /base2-verified/{ssl} --strip-components=1 -C /base2-openssl-source;',
    '  cd /base2-openssl-source;',
    f'  ./Configure linux-x86_64 no-shared no-module no-tests -fPIC --prefix={prefix} --libdir=lib --openssldir=/etc/ssl;',
    '  make -j4 build_sw;',
    '  make install_sw;',
    f'  {prefix}/bin/openssl version;',
    f'  test -f {prefix}/lib/libssl.a; test -f {prefix}/lib/libcrypto.a;',
    f"  ! find {prefix} -name '*.so*' | grep -q ."
))+'\n'
prelude += f'ENV PKG_CONFIG_PATH={prefix}/lib/pkgconfig:/usr/local/lib/pkgconfig\nENV CMAKE_PREFIX_PATH={prefix}:/usr/local\nENV CPATH={prefix}/include LIBRARY_PATH={prefix}/lib\n'
prelude += bs.join((
    'RUN test "$(pkg-config --modversion openssl)" = 3.5.10 &&',
    f'    test "$(pkg-config --variable=prefix openssl)" = {prefix} &&',
    f'    test "$(pkg-config --variable=prefix libcrypto)" = {prefix}'
))+'\n\n'
replace(marker, prelude + marker)

replace('ARG LIBRTMP_URL="git://git.ffmpeg.org/rtmpdump.git"','ARG LIBRTMP_URL="https://git.ffmpeg.org/rtmpdump.git"')
replace(bs.join(('  git clone "$LIBRTMP_URL" && cd rtmpdump &&',
                 '  git checkout --recurse-submodules $LIBRTMP_COMMIT &&',
                 '  make SYS=posix SHARED=off -j$(nproc) install')),
        bs.join(('  mkdir rtmpdump && cd rtmpdump && git init &&',
                 '  git -c protocol.version=2 fetch --depth=1 "$LIBRTMP_URL" "$LIBRTMP_COMMIT" &&',
                 '  git checkout --detach "$LIBRTMP_COMMIT" &&',
                 '  test "$(git rev-parse HEAD)" = "$LIBRTMP_COMMIT" &&',
                 '  git archive --format=tar HEAD > /base2-verified/librtmp.tar &&',
                 "  echo '0cba5d49d41b5e35a34ea8230124ed853eeeac19091d17a4188a47c31a17d352  /base2-verified/librtmp.tar' | sha256sum -c - &&",
                 f'  make SYS=posix SHARED=off CRYPTO=OPENSSL XCFLAGS=-fPIC INC=-I{prefix}/include XLDFLAGS=-L{prefix}/lib -j4 install')))
replace('  cargo cinstall --release','  test -s Cargo.lock && cargo cinstall --locked --release')
for source in ('rabbitmq-c.tar.gz', 'libsrt.tar.gz', 'libssh.tar.gz'):
    start=text.index('  wget $WGET_OPTS -O '+source)
    end=text.index('\n\n',start)
    chunk=text[start:end]
    assert chunk.count('  cmake'+bs)==1
    if source == 'libsrt.tar.gz':
        custom=chunk.replace('    -DOPENSSL_USE_STATIC_LIBS=ON'+bs,'    -DSRT_USE_OPENSSL_STATIC_LIBS=ON'+bs)
        names=('pkgcfg_lib_SSL_crypto','pkgcfg_lib_SSL_ssl')
    else:
        custom=chunk
        names=('OPENSSL_CRYPTO_LIBRARY','OPENSSL_SSL_LIBRARY')
    custom=custom.replace('  cmake'+bs,bs.join(('  cmake',f'    -DOPENSSL_ROOT_DIR={prefix}','    -DOPENSSL_USE_STATIC_LIBS=ON','')),1)
    custom=custom.replace('    .. &&'+bs,bs.join(('    .. &&',f"  grep -Fx '{names[0]}:FILEPATH={prefix}/lib/libcrypto.a' CMakeCache.txt &&",f"  grep -Fx '{names[1]}:FILEPATH={prefix}/lib/libssl.a' CMakeCache.txt &&",'')),1)
    replace(chunk,custom)

replace('ARG FFMPEG_VERSION=9.0.1\nARG FFMPEG_URL="https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.bz2"\nARG FFMPEG_SHA256=3317ad21d5e2c2eab8423ae6f49b12463960055925f39a025496964afeb9042c',f'ARG FFMPEG_VERSION=9.0.3\nCOPY verified/{ff} /base2-verified/{ff}')
replace(bs.join(('  wget $WGET_OPTS -O ffmpeg.tar.bz2 "$FFMPEG_URL" &&',
                 '  echo "$FFMPEG_SHA256  ffmpeg.tar.bz2" | sha256sum -c - &&',
                 '  tar $TAR_OPTS ffmpeg.tar.bz2 && cd ffmpeg* &&','')),
        bs.join((f"  echo '{ffsha}  /base2-verified/{ff}' | sha256sum -c - &&",
                 f'  tar $TAR_OPTS /base2-verified/{ff} && cd ffmpeg-9.0.3 &&',
                 '  test "$(pkg-config --modversion openssl)" = 3.5.10 &&','')))
replace('  /checkelf /usr/local/bin/ffprobe',
        bs.join(('  /checkelf /usr/local/bin/ffprobe &&',
                 '  for binary in /usr/local/bin/ffmpeg /usr/local/bin/ffprobe; do',
                 '''    strings "$binary" | grep -Fx 'OpenSSL 3.5.10 1 Dec 2026' || exit 1;''',
                 '''    ! strings "$binary" | grep -E '^OpenSSL [0-9]+\\.[0-9]+\\.[0-9]+' | grep -vFx 'OpenSSL 3.5.10 1 Dec 2026' || exit 1;''',
                 '  done')))

def switches(dockerfile):
    begin=dockerfile.index('  ./configure'+bs, dockerfile.index('ARG FFMPEG_VERSION'))
    end=dockerfile.index('  || (cat ffbuild/config.log ; false)',begin)
    return dockerfile[begin:end]

assert switches(baseline)==switches(text) and switches(text).count('--enable-lib')==52
Path('Dockerfile.candidate').write_text(text)
print('All 52 external switches and existing FFmpeg build profile unchanged.')

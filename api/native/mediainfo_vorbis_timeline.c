/* Qualified-path draft: POSIX musl, signed pinned libvorbisfile headers/runtime. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <inttypes.h>
#include <signal.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <unistd.h>
#include <vorbis/vorbisfile.h>

enum { LIMIT = 2 * 1024 * 1024, MAX_CALLS = 100000, READ_MAX = 1024 * 1024 };
struct source { unsigned char *bytes; size_t n, pos, read, calls; int invalid; };

static size_t rd(void *out, size_t size, size_t count, void *opaque) {
    struct source *s = opaque;
    if (!size || !count) return 0;
    if (++s->calls > MAX_CALLS || size > READ_MAX || count > READ_MAX / size) {
        s->invalid = 1; return 0;
    }
    size_t items = (s->n-s->pos)/size;
    if (items > count) items = count;
    size_t bytes = items * size;
    /* Explicit upper bound for callbacks; never mistake budget exhaustion for EOF. */
    if (bytes > 8*s->n-s->read) { s->invalid = 1; return 0; }
    memcpy(out, s->bytes+s->pos, bytes);
    s->pos += bytes;
    s->read += bytes;
    return items;
}
static int sk(void *opaque, ogg_int64_t offset, int whence) {
    struct source *s = opaque;
    if (++s->calls > MAX_CALLS) { s->invalid = 1; return -1; }
    ogg_int64_t base;
    if (whence == SEEK_SET) base = 0;
    else if (whence == SEEK_CUR) base = (ogg_int64_t)s->pos;
    else if (whence == SEEK_END) base = (ogg_int64_t)s->n;
    else { s->invalid = 1; return -1; }
    if (offset < -base || offset > (ogg_int64_t)s->n-base) return -1;
    s->pos = (size_t)(base+offset);
    return 0;
}
static long tl(void *opaque) { return (long)((struct source *)opaque)->pos; }

int main(void) {
    pid_t parent = getppid();
    if (parent <= 1 || prctl(PR_SET_PDEATHSIG, SIGKILL) != 0 || getppid() != parent) return 2;
    const struct rlimit output_cap = {128, 128};
    const struct rlimit cpu_cap = {4, 4};
    if (setrlimit(RLIMIT_FSIZE, &output_cap) != 0 || setrlimit(RLIMIT_CPU, &cpu_cap) != 0) return 2;
    struct source s = {0};
    OggVorbis_File vf;
    memset(&vf, 0, sizeof(vf));
    s.bytes = malloc(LIMIT+1);
    if (!s.bytes) return 2;
    s.n = fread(s.bytes, 1, LIMIT+1, stdin);
    int status = 3;  /* invalid or over-budget input */
    if (!s.n || s.n > LIMIT || ferror(stdin) || !feof(stdin)) goto free_input;
    const ov_callbacks callbacks = { rd, sk, NULL, tl };
    status = 4;  /* invalid or unsupported codec stream */
    if (ov_open_callbacks(&s, &vf, NULL, 0, callbacks) != 0) goto free_input;
    if (s.invalid || ov_seekable(&vf) != 1 || ov_streams(&vf) != 1) goto clear;
    vorbis_info *info = ov_info(&vf, 0);
    if (!info || info->rate < 8000 || info->rate > 384000 ||
        info->channels < 1 || info->channels > 16) goto clear;
    const long rate = info->rate;
    const ogg_int64_t declared = ov_pcm_total(&vf, 0);
    if (declared < 1 || declared > 28800LL*rate || ov_pcm_seek(&vf, 0) != 0) goto clear;
    ogg_int64_t decoded = 0;
    for (unsigned i = 0; i < MAX_CALLS; ++i) {
        float **pcm = NULL;
        int stream = -1;
        const long got = ov_read_float(&vf, &pcm, 4096, &stream);
        if (s.invalid || got < 0) goto clear;
        if (got == 0) {
            if (decoded != declared || ov_pcm_tell(&vf) != declared) goto clear;
            if (printf("%ld %" PRId64 "\n", rate, (int64_t)decoded) < 0) goto clear;
            status = 0;
            goto clear;
        }
        if (stream != 0 || !pcm || got > 4096 || got > declared-decoded) goto clear;
        decoded += got;
    }
clear:
    ov_clear(&vf);
free_input:
    free(s.bytes);
    return status;
}

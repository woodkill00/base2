/* Freestanding PCM read aggregation for bounded Opus verification.
 * No direct codec calls other than verified pinned libopusfile pointers.
 * Checked on each iteration exactly as the Python decoder, with a small
 * batch boundary for Python wall and cumulative CPU deadline checks.
 */
typedef int (*Read)(void*, float*, int, int*);
typedef long long (*Tell)(void*);
__attribute__((visibility("default")))
int checked_opus_batch(void *h, Read read, Tell tell, float *pcm,
                       int capacity, int frames, int count,
                       long long expected, long long *decoded_io,
                       int *calls_out) {
    long long decoded = *decoded_io;
    int n;
    *calls_out = 0;
    if (count <= 0 || count > 256 || decoded < 0 || decoded > expected ||
        frames != 5760 || capacity < frames || capacity > 2 * frames)
        return -4;
    for (n=0; n<count; ++n) {
        int link = -1;
        int got = read(h, pcm, capacity, &link);
        *calls_out = n+1;
        if (got == 0) {
            if (decoded != expected || tell(h) != expected) return -2;
            *decoded_io = decoded;
            return 0;
        }
        if (got < 0) return -1;
        if (link != 0 || got > frames || got > expected-decoded) return -2;
        decoded += got;
    }
    *decoded_io = decoded;
    return 1;
}

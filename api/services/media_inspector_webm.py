"""Bounded timeline proofs for complete saved WebM, not a live input."""
import ctypes as C
from fractions import Fraction
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

HELPER = "/usr/bin/base2-mediainfo-webm-timeline"
# Match the inspector source-upload ceiling; the same stdin pipe is used.
CAP_BYTES = 25 * 1024**2
CAP_NS = 28_800_000_000_000
CAP_FRAMES = 10_000
OUTPUT = re.compile(rb"code=0 ns=([1-9][0-9]{0,13}) frames=([1-9][0-9]{0,4})\n")


class WebMTimelineError(ValueError):
    def __init__(self, code, *, helper_exit=None, receipt_bytes=None):
        super().__init__(code)
        self.helper_exit = helper_exit
        self.receipt_bytes = receipt_bytes


def saved_webm_timeline(content, *, deadline, clock=time.monotonic):
    if type(content) is not bytes or not 0 < len(content) <= CAP_BYTES:
        raise WebMTimelineError("media_webm_timeline_budget")
    available = deadline - clock()
    if not available > 0:
        raise WebMTimelineError("media_webm_timeline_budget")
    try:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                (HELPER,), input=content, stdout=output, stderr=subprocess.DEVNULL,
                timeout=min(6, available), check=False, close_fds=True,
                env={"LC_ALL": "C"}, cwd="/",
            )
            output.seek(0)
            receipt = output.read(81)
    except (OSError, subprocess.SubprocessError) as exc:
        raise WebMTimelineError("media_webm_timeline_helper") from exc
    context = {"helper_exit": result.returncode, "receipt_bytes": len(receipt)}
    if clock() >= deadline:
        raise WebMTimelineError("media_webm_timeline_budget", **context)
    if result.returncode in {2, 3, 4, 10, 11, 12, 13, 14, 15, 16}:
        raise WebMTimelineError("media_webm_structure_incomplete", **context)
    if result.returncode in {21, 22, 24, 25}:
        raise WebMTimelineError("media_webm_timeline_unqualified", **context)
    if result.returncode in {1, 23, 26}:
        raise WebMTimelineError("media_webm_timeline_budget", **context)
    if result.returncode:
        raise WebMTimelineError("media_webm_timeline_helper", **context)
    valid = OUTPUT.fullmatch(receipt) if len(receipt) <= 80 else None
    if not valid:
        raise WebMTimelineError("media_webm_timeline_receipt_invalid", **context)
    end, frames = (int(value) for value in valid.groups())
    if not 0 < end <= CAP_NS or not 2 <= frames <= CAP_FRAMES:
        raise WebMTimelineError("media_webm_timeline_receipt_invalid", **context)
    return end, frames

TICK=1_000_000
ELF='349b248acbed868db36644816fe2704112bccfbcc57c5946920c596783c5ced8'
PINNED_LIB=Path('/usr/lib/libopus.so.0')
class ReviewError(ValueError):
    pass
def need(ok, reason):
    if not ok:
        raise ReviewError(reason)
def vint(b,p,e,*,ident=False):
    need(p<e and b[p]!=0,'vint')
    n=9-b[p].bit_length()
    need(n <= (4 if ident else 8) and p+n<=e,'vint')
    v=int.from_bytes(b[p:p+n],'big')
    mark=1<<(7*n)
    return (v if ident else v^mark),p+n,not ident and v==2*mark-1
def integer(b, *, signed=False):
    need(1<=len(b)<=8,'field')
    return int.from_bytes(b,'big',signed=signed)
def nearest(x):
    need(x>=0,'duration_negative')
    return (2*x.numerator+x.denominator)//(2*x.denominator)
def endpoints(v,n):
    need(type(v) is int and type(n) is int and 0<max(v,n)<=CAP_NS and min(v,n)>0,'duration_budget')
    return max(v,n)

class PCM:
    def __init__(self):
        with PINNED_LIB.open('rb') as f:
            need(hashlib.file_digest(f,'sha256').hexdigest()==ELF,'opus_identity')
        dll=C.CDLL(str(PINNED_LIB),mode=os.RTLD_LOCAL|os.RTLD_NOW)
        self.new=dll.opus_decoder_create
        self.new.argtypes=[C.c_int,C.c_int,C.POINTER(C.c_int)]
        self.new.restype=C.c_void_p
        self.decode=dll.opus_decode_float
        self.decode.argtypes=[C.c_void_p,C.c_void_p,C.c_int32,C.POINTER(C.c_float),C.c_int,C.c_int]
        self.decode.restype=C.c_int
        self.free=dll.opus_decoder_destroy
        self.free.argtypes=[C.c_void_p]
        self.free.restype=None
        error=C.c_int(-1)
        self.handle=self.new(48000,1,C.byref(error))
        if self.handle and error.value!=0:
            self.free(self.handle)
            self.handle=None
        need(self.handle and error.value==0,'opus_create')
        self.out=(C.c_float*960)()
        self.calls=0
    def packet(self,data):
        need(1<len(data)<=1275,'packet_size')
        self.calls+=1
        need(self.calls<=10000,'packet_budget')
        # Exact bounded single-packet bytes; never use libopus PLC.
        n=self.decode(self.handle,C.c_char_p(bytes(data)),len(data),self.out,960,0)
        need(n==960,'opus_pcm_count')
        return n
    def close(self):
        if self.handle:
            self.free(self.handle)
            self.handle=None

def _saved_pair_measure(data, *, deadline):
    need(type(data) is bytes and 0<len(data)<=CAP_BYTES,'byte_budget')
    b=memoryview(data)
    nodes=0
    def rows(p,e,outer=False):
        nonlocal nodes
        while p<e:
            tag,p,_=vint(b,p,e,ident=True)
            size_at=p
            n,start,unknown=vint(b,p,e)
            need(not unknown or outer and tag==0x18538067,'unknown_nested')
            end=e if unknown else start+n
            nodes+=1
            need(end<=e and nodes<=10000,'length_or_budget')
            need(time.monotonic()<deadline,'deadline')
            yield tag,start,end,unknown,size_at
            p=end
        need(p==e,'length_or_budget')
    def unique(p,e):
        d={}
        for tag,s,t,_u,_ in rows(p,e):
            need(tag not in d,'duplicate_field')
            d[tag]=(s,t)
        return d
    def field(d,k,err):
        need(k in d,err)
        s,t=d[k]
        return b[s:t]
    def exact(d,k,val,err):
        need(bytes(field(d,k,err))==val,err)
    top=list(rows(0,len(b),True))
    need([x[0] for x in top]==[0x1A45DFA3,0x18538067],'root')
    exact(unique(*top[0][1:3]),0x4282,b'webm','doctype')
    seg_unknown=top[1][3]
    need(seg_unknown,'saved_closure')
    child=list(rows(*top[1][1:3]))
    need(all(x[0] in {0x114D9B74,0x1549A966,0x1654AE6B,0x1254C367,0x1F43B675,0xEC,0x1C53BB6B} for x in child),'segment_child')
    def select(t):
        z=[x for x in child if x[0]==t]
        need(len(z)==1,'level_one')
        return z[0][1:3]
    info=unique(*select(0x1549A966))
    need(integer(field(info,0x2AD7B1,'scale'))==TICK,'scale')
    need(not seg_unknown or 0x4489 not in info,'saved_info_duration')
    tr=list(rows(*select(0x1654AE6B)))
    need(len(tr)==2 and all(x[0]==0xAE for x in tr),'tracks')
    v,a=(unique(*x[1:3]) for x in tr)
    for track, kind, codec in [(v,1,b'V_VP8'),(a,2,b'A_OPUS')]:
        need(integer(field(track,0xD7,'track'))==kind and integer(field(track,0x83,'track'))==kind,'track')
        exact(track,0x86,codec,'track_codec')
        need(not set(track)&{0x537F,0x23314F,0x6D80},'unsupported_track_timing')
    f=integer(field(v,0x23E383,'video_default'))
    need(f==100*TICK,'video_default')
    need(0xE0 in v,'dimensions')
    vt=unique(*v[0xE0])
    width=integer(field(vt,0xB0,'dimensions'))
    height=integer(field(vt,0xBA,'dimensions'))
    need(0<width<=16383 and 0<height<=16383 and width*height<=3840*2160,'dimensions')
    h=bytes(field(a,0x63A2,'opus_head'))
    need(len(h)==19 and h[:10]==b'OpusHead\x01\x01' and h[12:16]==(48000).to_bytes(4,'little') and h[16:]==bytes(3),'opus_head')
    pre=int.from_bytes(h[10:12],'little')
    delay=integer(field(a,0x56AA,'codec_delay'))
    need(pre*1_000_000_000==48000*delay and pre==312,'codec_delay')
    need(integer(field(a,0x56BB,'seek_preroll'))==80*TICK,'seek_preroll')
    if 0x23E383 in a:
        need(integer(field(a,0x23E383,'audio_default'))==20*TICK,'audio_default')
    clusters=[x for x in child if x[0]==0x1F43B675]
    need(bool(clusters) and (not seg_unknown or child[-1][0]==0x1F43B675),'saved_closure')
    pcm=PCM()
    video=audio=0
    audio_prior=-1
    total=0
    terminal=None
    try:
        for _,cp,ce,_,_ in clusters:
            raw=list(rows(cp,ce))
            ts=[x for x in raw if x[0]==0xE7]
            need(len(ts)==1,'cluster_timestamp')
            base=integer(b[ts[0][1]:ts[0][2]])
            for t,ps,pe,_,_ in raw:
                if t in {0xE7,0xEC}:
                    continue
                need(terminal is None and t in {0xA3,0xA0},'terminal_not_last')
                ext=None
                if t==0xA0:
                    group=unique(ps,pe)
                    need(set(group)=={0xA1,0x9B,0x75A2},'terminal_fields')
                    bs=integer(field(group,0x9B,'terminal_fields'))
                    pad=integer(field(group,0x75A2,'terminal_fields'),signed=True)
                    ps,pe=group[0xA1]
                    ext=(bs,pad)
                track,ps,u=vint(b,ps,pe)
                need(not u and ps+3<pe and not b[ps+2]&6 and track in {1,2},'block')
                rel=int.from_bytes(b[ps:ps+2],'big',signed=True)
                need(rel>=0,'block_timestamp')
                t_ns=(base+rel)*TICK
                need(0<=t_ns<=CAP_NS,'block_timestamp')
                packet=b[ps+3:pe]
                if track==1:
                    need(ext is None and t_ns==video*f,'video_cadence')
                    # Visible VP8 frames only. Validate key-frame sync/dimensions on first frame.
                    need(len(packet)>=3 and (packet[0]&0x10)!=0,'vp8_header')
                    if not video:
                        need(not packet[0]&1,'vp8_header')
                    if not packet[0]&1:
                        need(len(packet)>=10 and bytes(packet[3:6])==b'\x9d\x01\x2a','vp8_header')
                        need((int.from_bytes(packet[6:8],'little')&0x3fff)==width and (int.from_bytes(packet[8:10],'little')&0x3fff)==height,'vp8_header')
                    video+=1
                else:
                    need(t_ns>audio_prior and abs(t_ns-total*1_000_000_000//48000)<=TICK,'audio_cadence')
                    n=pcm.packet(packet)
                    total+=n
                    audio+=1
                    audio_prior=t_ns
                    if ext is not None:
                        duration,pad=ext
                        need(0<pad<20*TICK and pad*48000%1_000_000_000==0,'terminal_padding')
                        net=Fraction(n*1_000_000_000,48000)-pad
                        ticks=nearest(net/TICK)
                        need(duration==ticks and ticks>0,'terminal_duration')
                        terminal=(t_ns+ticks*TICK,pad)
    finally:
        pcm.close()
    need(video>1 and audio>1 and terminal is not None,'terminal_missing')
    end=endpoints(video*f,terminal[0])
    audible=total-pre-terminal[1]*48000//1_000_000_000
    need(audible>0,'opus_pcm_count')
    need(time.monotonic()<deadline,'deadline')
    return end, video, audio, width, height, Fraction(audible*1_000_000_000,48000)

PAIR_OUTPUT = re.compile(rb"code=0 ns=([1-9][0-9]{0,13}) frames=([1-9][0-9]{0,4}) audio=([1-9][0-9]{0,4}) w=([1-9][0-9]{0,4}) h=([1-9][0-9]{0,4})\n")


def _saved_pair_native(content, *, deadline, clock=time.monotonic):
    if type(content) is not bytes or not 0 < len(content) <= CAP_BYTES:
        raise WebMTimelineError('media_webm_timeline_budget')
    available = deadline - clock()
    if not available > 0:
        raise WebMTimelineError('media_webm_timeline_budget')
    try:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                (HELPER, '--saved-vp8-opus'), input=content, stdout=output, stderr=subprocess.DEVNULL,
                timeout=min(6, available), check=False, close_fds=True, env={'LC_ALL': 'C'}, cwd='/',
            )
            output.seek(0)
            receipt = output.read(81)
    except (OSError, subprocess.SubprocessError) as exc:
        raise WebMTimelineError('media_webm_timeline_helper') from exc
    context = {'helper_exit': result.returncode, 'receipt_bytes': len(receipt)}
    if clock() >= deadline or result.returncode in {1, 23, 26}:
        raise WebMTimelineError('media_webm_timeline_budget', **context)
    if result.returncode in {2, 3, 4, 10, 11, 12, 13, 14, 15, 16, 28}:
        raise WebMTimelineError('media_webm_structure_incomplete', **context)
    if result.returncode in {21, 22, 24, 25, 27}:
        raise WebMTimelineError('media_webm_timeline_unqualified', **context)
    if result.returncode == 29:
        raise WebMTimelineError('media_webm_timeline_disagreement', **context)
    if result.returncode:
        raise WebMTimelineError('media_webm_timeline_helper', **context)
    match = PAIR_OUTPUT.fullmatch(receipt) if len(receipt) <= 80 else None
    if not match:
        raise WebMTimelineError('media_webm_timeline_receipt_invalid', **context)
    ns, frames, audio, width, height = (int(x) for x in match.groups())
    if (not 0 < ns <= CAP_NS or min(frames, audio) < 2 or frames + audio > CAP_FRAMES
            or not 0 < width <= 16383 or not 0 < height <= 16383 or width*height > 3840*2160):
        raise WebMTimelineError('media_webm_timeline_receipt_invalid', **context)
    return ns, frames, audio, width, height


def corroborate_saved_vp8_opus(content, initial, full_observe, *, deadline):
    """Cross-check raw mux end separately from authenticated playback; no lone fallback."""
    try:
        ns, frames, audio, width, height, playback_ns = _saved_pair_measure(content, deadline=deadline)
    except (ReviewError, OSError) as exc:
        if str(exc) in {'deadline', 'byte_budget', 'duration_budget', 'packet_budget'}:
            code = 'media_webm_timeline_budget'
        elif str(exc) in {'length_or_budget', 'unknown_nested','saved_closure','terminal_not_last','terminal_missing','vint'}:
            code = 'media_webm_structure_incomplete'
        else:
            code = 'media_webm_timeline_unqualified'
        raise WebMTimelineError(code) from exc
    native_ns, n_frames, n_audio, n_width, n_height = _saved_pair_native(content, deadline=deadline)
    if abs(ns-native_ns) > TICK or (frames,audio,width,height) != (n_frames,n_audio,n_width,n_height):
        raise WebMTimelineError('media_webm_timeline_disagreement')
    full = full_observe()
    ms = full.duration_milliseconds
    if (initial.duration_milliseconds is not None or initial.media_type != 'video/webm'
            or full.media_type != 'video/webm'
            or (initial.width,initial.height,initial.stream_count)!=(width,height,2)
            or (full.width,full.height,full.stream_count)!=(width,height,2)
            or type(ms) not in (int,float) or not math.isfinite(ms)
            or abs(Fraction(ms)*1_000_000 - playback_ns)>TICK):
        raise WebMTimelineError('media_webm_timeline_disagreement')
    if time.monotonic() >= deadline:
        raise WebMTimelineError('media_webm_timeline_budget')
    # Keep the conservative raw mux endpoint; playback is corroborating evidence only.
    return max(ns,native_ns)

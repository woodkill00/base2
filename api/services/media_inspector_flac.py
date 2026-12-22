"""Bounded full decoded sample proof for one independently checked Ogg-FLAC link."""
import ctypes as c
from fractions import Fraction
from hashlib import sha256
import os
from pathlib import Path
from api.services.media_inspector_ogg_structure import MAX_BYTES, OggTopologyError, split_flac_links

LIBRARY = Path('/usr/lib/libFLAC.so.14')
ELF_SHA256 = 'e2944b579d530778f83744395473a882b4913adbac3518e1a2cb5ee1a17a69c4'
MAX_MS = 28_800_000

class FlacTimelineError(ValueError):
    pass

def _measure(data, expected_rate, channels, expected, byte_digest):
    try:
        with LIBRARY.open('rb') as f:
            payload = f.read(1024**2 + 1)
        if len(payload) != 444120 or sha256(payload).hexdigest() != ELF_SHA256:
            raise FlacTimelineError('media_audio_flac_library_identity')
        lib = c.CDLL(str(LIBRARY), mode=os.RTLD_NOW|os.RTLD_LOCAL)
    except OSError as exc:
        raise FlacTimelineError('media_audio_flac_library_unavailable') from exc
    p,i,n,u=c.c_void_p,c.c_int,c.c_size_t,c.c_uint
    def bind(name,args,res):
        fn=getattr(lib,'FLAC__stream_decoder_'+name)
        fn.argtypes,fn.restype=args,res
        return fn
    new=bind('new',[],p)
    delete=bind('delete',[p],None)
    init=bind('init_ogg_stream',[p]+[p]*9,i)
    process=bind('process_until_end_of_stream',[p],i)
    finish=bind('finish',[p],i)
    state=bind('get_state',[p],i)
    set_md5=bind('set_md5_checking',[p,i],i)
    rate=bind('get_sample_rate',[p],u)
    block=bind('get_blocksize',[p],u)
    channel_count=bind('get_channels',[p],u)
    pos=samples=calls=0
    fault=False
    seen_error=False
    seen_eof=False
    digest=sha256()
    @c.CFUNCTYPE(i,p,p,c.POINTER(n),p)
    def read(_,buf,cap,__):
        nonlocal pos,calls,fault,seen_eof
        calls+=1
        want=cap[0]
        if not buf or not 0<want<=1024**2 or calls>65536:
            fault=True
            cap[0]=0
            return 2
        take=min(want,len(data)-pos)
        cap[0]=take
        if not take:
            seen_eof=True
            return 1
        span=data[pos:pos+take]
        c.memmove(buf,span,take)
        digest.update(span)
        pos+=take
        return 0
    @c.CFUNCTYPE(i,p,p,p,p)
    def write(dec,frame,buf,_):
        nonlocal samples,fault
        got=block(dec)
        if (not frame or not buf or rate(dec)!=expected_rate or channel_count(dec)!=channels
                or not 1<=got<=65535 or got>expected-samples):
            fault=True
            return 1
        samples+=got
        return 0
    @c.CFUNCTYPE(None,p,p,p)
    def metadata(dec,value,_):
        pass
    @c.CFUNCTYPE(None,p,i,p)
    def error(dec,status,_):
        nonlocal seen_error
        seen_error=True
    handle=new()
    if not handle:
        raise FlacTimelineError('media_audio_flac_unavailable')
    try:
        if set_md5(handle,1)!=1 or init(handle,read,None,None,None,None,write,metadata,error,None)!=0:
            raise FlacTimelineError('media_audio_flac_initialization')
        processed=process(handle)
        terminal=state(handle)
        ended=finish(handle)
        if (processed!=1 or terminal!=4 or ended!=1 or fault or seen_error
                or pos!=len(data) or digest.digest()!=byte_digest or samples!=expected):
            raise FlacTimelineError('media_audio_flac_decode_incomplete')
        return samples
    finally:
        delete(handle)

def certify_flac(data, *, cap_ms=MAX_MS, measure=_measure, checksum=None):
    if type(data) is not bytes or not 0<len(data)<=MAX_BYTES:
        raise FlacTimelineError('media_audio_flac_input_budget')
    if type(cap_ms) is not int or not 0<cap_ms<=MAX_MS:
        raise FlacTimelineError('media_audio_flac_limit_invalid')
    try:
        links=split_flac_links(data,**({} if checksum is None else {'checksum':checksum}))
    except OggTopologyError as exc:
        raise FlacTimelineError('media_audio_flac_topology_unqualified') from exc
    if len(links)!=1:
        raise FlacTimelineError('media_audio_flac_topology_unqualified')
    _, start,end,rate,goal=links[0]
    if start!=0 or end!=len(data) or not goal > 0:
        raise FlacTimelineError('media_audio_flac_topology_unqualified')
    packed=int.from_bytes(data[55:63],'big')
    channels=((packed>>41)&7)+1
    declared=packed&((1<<36)-1)
    if packed>>44!=rate or (declared and declared!=goal):
        raise FlacTimelineError('media_audio_flac_streaminfo_mismatch')
    duration=Fraction(goal*1000,rate)
    if duration>cap_ms:
        raise FlacTimelineError('media_duration_limit_exceeded')
    actual=measure(data,rate,channels,goal,sha256(data).digest())
    if type(actual) is not int or actual!=goal:
        raise FlacTimelineError('media_audio_flac_decode_incomplete')
    return duration

"""Narrow same-byte Ogg/Vorbis structural partition for the independent worker probe."""
import ctypes as c
import hashlib
import os
import time
from pathlib import Path

MAX_BYTES = 4 * 1024**2
# Matches the present 25 MiB media upload declaration ceiling. Retain an
# independent fail-closed bound in the worker for authenticated private jobs.
MAX_OPUS_BYTES = 25 * 1024**2
MAX_PAGES = 8192
MAX_LINKS = 16
MAX_SECONDS = 28_800

class OggTopologyError(ValueError):
    pass

def _crc_entry(b):
    c = b << 24
    for _ in range(8):
        c = ((c << 1) ^ (0x04C11DB7 if c & (1 << 31) else 0)) & 0xFFFFFFFF
    return c

_CRC = tuple(_crc_entry(i) for i in range(256))

def ogg_crc(page):
    c = 0
    for i, b in enumerate(page):
        c = ((c << 8) & 0xFFFFFFFF) ^ _CRC[(c >> 24) ^ (b if i < 22 or i >= 26 else 0)]
    return c

class _NativeOggPage(c.Structure):
    _fields_ = [('header', c.c_void_p), ('header_len', c.c_long),
                ('body', c.c_void_p), ('body_len', c.c_long)]


def native_ogg_checksum():
    """Bind existing pinned libogg inside the already resource-limited worker."""
    library = Path('/usr/lib/libogg.so.0')
    try:
        with library.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != (
                'f8c39fa585468f693c9c0cecbef9ebddc4f8c95501dbee0a0269aa60243d7c26'
            ):
                raise OggTopologyError('ogg_native_library_identity')
        library_handle = c.CDLL(str(library), mode=os.RTLD_LOCAL | os.RTLD_NOW)
        checksum = library_handle.ogg_page_checksum_set
        checksum.argtypes = [c.POINTER(_NativeOggPage)]
        checksum.restype = None
    except (OSError, AttributeError) as exc:
        raise OggTopologyError('ogg_native_library_unavailable') from exc

    def measure(page):
        if not 27 <= len(page) <= 65_307:
            raise OggTopologyError('ogg_page_size')
        header_size = 27 + page[26]
        if header_size > len(page):
            raise OggTopologyError('ogg_page_size')
        # libogg writes the computed checksum into only this private page copy.
        buffer = c.create_string_buffer(page, len(page))
        address = c.addressof(buffer)
        native = _NativeOggPage(address, header_size, address + header_size, len(page) - header_size)
        checksum(c.byref(native))
        return int.from_bytes(buffer[22:26], 'little')

    return measure


def _split_links(data, codec, checksum, *, deadline=None, cpu_deadline=None, packet_bounds=False):
    """Each span includes an exclusive serial, full BOS through EOS, and no tail."""
    byte_limit = MAX_OPUS_BYTES if codec == 'opus' else MAX_BYTES
    if type(data) is not bytes or not 0 < len(data) <= byte_limit:
        raise OggTopologyError("ogg_byte_budget")
    pos = 0
    active = None
    previous_granule = 0
    result = []
    used = set()
    # An Opus page consumes at least 27 header bytes plus a lacing byte.
    # The exact immutable input and decoder deadline bound every CRC and
    # traversal step; other codecs keep their existing independent page cap.
    page_bound = len(data) // 28 if codec == 'opus' else MAX_PAGES
    packet_slots = 0
    for page in range(page_bound + 1):
        if pos == len(data):
            if deadline is not None and time.monotonic() >= deadline:
                raise OggTopologyError("ogg_topology_deadline")
            if cpu_deadline is not None and time.process_time() >= cpu_deadline:
                raise OggTopologyError("ogg_topology_cpu_budget")
            if active is not None or not result:
                raise OggTopologyError("ogg_eos_missing")
            return tuple(result)
        if page == page_bound:
            raise OggTopologyError("ogg_page_budget")
        if page % 64 == 0:
            if deadline is not None and time.monotonic() >= deadline:
                raise OggTopologyError("ogg_topology_deadline")
            if cpu_deadline is not None and time.process_time() >= cpu_deadline:
                raise OggTopologyError("ogg_topology_cpu_budget")
        h = data[pos:pos+27]
        if len(h) != 27 or h[:5] != b"OggS\x00" or h[5] & ~7:
            raise OggTopologyError("ogg_header")
        flags,n = h[5],h[26]
        serial = int.from_bytes(h[14:18], "little")
        number = int.from_bytes(h[18:22], "little")
        segs = data[pos+27:pos+27+n]
        body = pos+27+n
        stop = body+sum(segs)
        if not n or len(segs) != n or stop > len(data):
            raise OggTopologyError("ogg_truncated")
        if checksum(data[pos:stop]) != int.from_bytes(h[22:26], "little"):
            raise OggTopologyError("ogg_crc")
        g = int.from_bytes(h[6:14], "little", signed=True)
        if flags & 2:
            if active is not None:
                raise OggTopologyError("ogg_multiplex_unqualified")
            ident_len = {'vorbis': 30, 'opus': 19, 'flac': 51}[codec]
            if serial in used or len(used) >= MAX_LINKS or number != 0 or flags != 2 or g != 0 or segs != bytes([ident_len]):
                raise OggTopologyError("ogg_bos")
            ident = data[body:stop]
            preskip = 0
            if codec == 'vorbis':
                if ident[:11] != b"\x01vorbis\x00\x00\x00\x00" or ident[29] != 1:
                    raise OggTopologyError("ogg_vorbis_identification")
                rate = int.from_bytes(ident[12:16], "little")
                small, large = ident[28]&15, ident[28]>>4
                if not 8000 <= rate <= 384000 or not 1 <= ident[11] <= 16 or not 6 <= small <= large <= 13:
                    raise OggTopologyError("ogg_vorbis_identification")
            elif codec == 'flac':
                if ident[:7] != b'\x7fFLAC\x01\x00' or ident[9:17] != b'fLaC\x00\x00\x00\x22':
                    raise OggTopologyError('ogg_flac_identification')
                rate = int.from_bytes(ident[27:35], 'big') >> 44
                if not 8000 <= rate <= 384000:
                    raise OggTopologyError('ogg_flac_identification')
            else:
                if ident[:8] != b'OpusHead' or ident[8] != 1 or ident[9] not in (1, 2) or ident[18] != 0:
                    raise OggTopologyError('ogg_opus_identification')
                rate = 48_000
                preskip = int.from_bytes(ident[10:12], 'little')
            used.add(serial)
            active = (serial,pos,rate,0,False,preskip)
            previous_granule = 0
            packet_slots = 0
        if active is None or serial != active[0] or number != active[3] or bool(flags&1) != active[4]:
            raise OggTopologyError("ogg_topology")
        # Ogg Opus granules count pre-skip; the duration ceiling counts playback.
        if g < -1 or g > active[2]*MAX_SECONDS + active[5] or (g >= 0 and g < previous_granule):
            raise OggTopologyError("ogg_granule")
        if g >= 0:
            previous_granule = g
        if codec == 'opus':
            # Every lacing value below 255 completes exactly one Ogg packet.
            # Count all slots (including headers), never trust packet TOCs
            # or declared duration to estimate native decoder call work.
            packet_slots += n - segs.count(255)
        if flags & 4:
            if g <= active[5] or segs[-1] == 255:
                raise OggTopologyError("ogg_eos")
            row = (serial, active[1], stop, active[2], g-active[5])
            if packet_bounds:
                row = (*row, packet_slots)
            result.append(row)
            active = None
        else:
            active = (*active[:3],number+1,segs[-1]==255,active[5])
        pos = stop
    raise OggTopologyError("ogg_page_budget")


def split_vorbis_links(data, *, checksum=ogg_crc):
    return _split_links(data, 'vorbis', checksum)


def split_opus_links(data, *, checksum=ogg_crc, deadline=None, cpu_deadline=None, packet_bounds=False):
    return _split_links(data, 'opus', checksum, deadline=deadline,
                        cpu_deadline=cpu_deadline, packet_bounds=packet_bounds)



def split_flac_links(data, *, checksum=ogg_crc):
    return _split_links(data, 'flac', checksum)

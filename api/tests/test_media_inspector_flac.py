import unittest
from fractions import Fraction
from hashlib import sha256

from api.services.media_inspector_ogg_structure import ogg_crc, split_flac_links
from api.services.media_inspector_flac import FlacTimelineError, certify_flac

def page(serial, number, flags, granule, content):
    hdr=bytearray(b'OggS\0'+bytes([flags])+granule.to_bytes(8,'little')
        +serial.to_bytes(4,'little')+number.to_bytes(4,'little')
        +bytes(4)+bytes([1,len(content)])+content)
    hdr[22:26]=ogg_crc(hdr).to_bytes(4,'little')
    return bytes(hdr)

def link(serial=44,declared=0,actual=33600):
    packed=(48000<<44)|(15<<36)|declared
    head=b'\x7fFLAC\x01\x00\x00\x01fLaC\x00\x00\x00\x22'
    first=page(serial,0,2,0,head+bytes(10)+packed.to_bytes(8,'big')+bytes(16))
    last=page(serial,1,4,actual,b'synthetic callback input')
    return first,last

class FlacContract(unittest.TestCase):
    def test_same_bytes_and_exact_sample_budget(self):
        sample=b''.join(link())
        calls=[]
        def measure(data,rate,ch,count,digest):
            calls.append((data,rate,ch,count,digest))
            return count
        self.assertEqual(certify_flac(sample,cap_ms=700,measure=measure),Fraction(700))
        self.assertEqual(calls,[(sample,48000,1,33600,sha256(sample).digest())])
        with self.assertRaisesRegex(FlacTimelineError,'duration_limit_exceeded'):
            certify_flac(sample,cap_ms=699,measure=measure)
        self.assertEqual(len(calls),1)

    def test_declared_and_callback_mismatch_fail_closed(self):
        with self.assertRaisesRegex(FlacTimelineError,'streaminfo_mismatch'):
            certify_flac(b''.join(link(declared=32000)),measure=lambda *_:33600)
        for wrong in (33599,33601,True):
            with self.assertRaisesRegex(FlacTimelineError,'decode_incomplete'):
                certify_flac(b''.join(link()),measure=lambda *_, wrong=wrong: wrong)

    def test_trailing_truncation_and_chains_fail_closed(self):
        sample=b''.join(link())
        for bad in (sample[:-1],sample+b'x',sample+b''.join(link(serial=45))):
            with self.assertRaisesRegex(FlacTimelineError,'topology_unqualified'):
                certify_flac(bad,measure=lambda *_: self.fail("unexpected native call"))

    def test_injected_crc_runs_on_every_page(self):
        a,b=link()
        calls=[]
        self.assertEqual(split_flac_links(a+b,checksum=lambda pg:(calls.append(pg),ogg_crc(pg))[1]),
                         ((44,0,len(a+b),48000,33600),))
        self.assertEqual(calls,[a,b])

import unittest
from fractions import Fraction
from api.services.media_inspector_ogg_structure import split_vorbis_links, ogg_crc, OggTopologyError
from api.services.media_inspector_vorbis import certify_vorbis, AudioTimelineError

def page(serial, number, flags, granule, body):
    h = bytearray(b"OggS\x00" + bytes([flags]) + granule.to_bytes(8,"little",signed=True)
        + serial.to_bytes(4,"little") + number.to_bytes(4,"little") + bytes(4)
        + bytes([1,len(body)]) + body)
    h[22:26] = ogg_crc(h).to_bytes(4,"little")
    return bytes(h)

def link(serial, rate, samples):
    header = b"\x01vorbis"+bytes(4)+b"\x01"+rate.to_bytes(4,"little")+bytes(12)+b"\xb8\x01"
    assert len(header) == 30
    return page(serial,0,2,0,header),page(serial,1,4,samples,b"synthetic-test-data")

a = link(1,44100,17640)
b = link(2,48000,24000)
a_bytes = b"".join(a)
b_bytes = b"".join(b)
chain = a_bytes+b_bytes
facts = {a_bytes:(44100,17640),b_bytes:(48000,24000)}

class VorbisTimelineTests(unittest.TestCase):
    def test_same_byte_mixed_rate_chain(self):
        self.assertEqual(certify_vorbis(chain,measure=facts.__getitem__),900)
        self.assertEqual(certify_vorbis(a_bytes,measure=facts.__getitem__),400)
        for cap in (750,899):
            with self.assertRaisesRegex(AudioTimelineError,"media_duration_limit_exceeded"):
                certify_vorbis(chain,cap_ms=cap,measure=facts.__getitem__)
        for cap in (900,901):
            self.assertEqual(certify_vorbis(chain,cap_ms=cap,measure=facts.__getitem__),900)

    def test_multiplex_does_not_sum(self):
        calls = []
        interleaved = b"".join((a[0],b[0],a[1],b[1]))
        with self.assertRaisesRegex(OggTopologyError,"ogg_multiplex_unqualified"):
            split_vorbis_links(interleaved)
        with self.assertRaisesRegex(AudioTimelineError,"media_audio_topology_unqualified"):
            certify_vorbis(interleaved,measure=calls.append)
        self.assertEqual(calls,[])

    def test_crc_truncation_duplicate_and_trailing_reject(self):
        for malformed in (chain[:-1],chain[:-1]+bytes([chain[-1]^1]),a_bytes+a_bytes,chain+b"x",a[0]):
            with self.subTest(length=len(malformed)):
                with self.assertRaises(AudioTimelineError):
                    certify_vorbis(malformed,measure=facts.__getitem__)

    def test_mismatched_same_span_native_facts_reject(self):
        for wrong in ((48000,17640),(44100,17639)):
            with self.assertRaisesRegex(AudioTimelineError,"media_audio_independent_measurement_mismatch"):
                certify_vorbis(chain,measure=lambda _: wrong)

    def test_chain_cap_comparison_has_no_rounding(self):
        aa = b"".join(link(1,44100,44))
        bb = b"".join(link(2,48000,48))
        parts={aa:(44100,44),bb:(48000,48)}
        self.assertEqual(certify_vorbis(aa+bb,cap_ms=2,measure=parts.__getitem__),Fraction(881,441))
        with self.assertRaisesRegex(AudioTimelineError,"media_duration_limit_exceeded"):
            certify_vorbis(aa+bb,cap_ms=1,measure=parts.__getitem__)

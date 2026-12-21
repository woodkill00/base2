"""Pure worker Opus contract checks; test loader supplies topology in isolation."""
from fractions import Fraction
from unittest import TestCase
from unittest.mock import patch
from api.services import media_inspector_opus as p

def head(channels=1, preskip=312, family=0, version=1):
    return (b"OggS\0\x02"+bytes(20)+b"\x01\x13"+b"OpusHead"
            +bytes((version,channels))+preskip.to_bytes(2,"little")
            +bytes(6)+bytes((family,)))

class TestOpusTimeline(TestCase):
    def test_strict_family_zero_and_channel_shape(self):
        self.assertEqual(p._head(head()),(1,312))
        self.assertEqual(p._head(head(channels=2,preskip=0)),(2,0))
        for malformed in (head(family=1),head(version=2),head(channels=0),
                          head(channels=3),head()[:-1],b"junk"):
            with self.assertRaisesRegex(p.OpusTimelineError,"head_unqualified"):
                p._head(malformed)

    def test_stereo_counts_per_channel_and_prefers_exact_fraction(self):
        data = head(channels=2) + b"same-byte-link"
        links = [(7,0,len(data),48000,46080)]  # EOS 46,392, pre-skip 312.
        calls=[]
        def measure(*args):
            calls.append(args)
            return 46080
        with patch.object(p,"split_opus_links",return_value=links):
            self.assertEqual(p.certify_opus(data,cap_ms=960,measure=measure),Fraction(960))
            self.assertEqual(calls,[(data,2,46080)])
            with self.assertRaisesRegex(p.OpusTimelineError,"duration_limit_exceeded"):
                p.certify_opus(data,cap_ms=959,measure=measure)
            self.assertEqual(len(calls),1)

    def test_decode_requires_full_read_and_tell(self):
        def ok(pieces, tell, expected=960):
            it=iter(pieces)
            return p._decode_count(lambda:next(it),lambda:tell,expected)
        self.assertEqual(ok([(480,0),(480,0),(0,-1)],960),960)
        for pieces,tell in (([(960,0),(0,-1)],959), ([(859,0),(0,-1)],859),
                            ([(961,0)],961), ([(960,1)],960), ([(-3,0)],0)):
            with self.assertRaises(p.OpusTimelineError):
                ok(pieces,tell)
        with patch.object(p,"MAX_CALLS",2), self.assertRaisesRegex(p.OpusTimelineError,"call_budget"):
            ok([(240,0),(240,0),(480,0)],960)

    def test_link_partition_and_measurement_do_not_allow_bypass(self):
        a=head()+b"first"
        b=head(preskip=120)+b"second"
        data=a+b
        rows=[(7,0,len(a),48000,46080),(8,len(a),len(data),48000,24000)]
        def measure(span,channels,expected):
            self.assertIn(span,(a,b))
            self.assertEqual(channels,1)
            return expected
        with patch.object(p,"split_opus_links",return_value=rows):
            self.assertEqual(p.certify_opus(data,measure=measure),1460)
            with self.assertRaisesRegex(p.OpusTimelineError,"decoded_count_mismatch"):
                p.certify_opus(data,measure=lambda *_:46079)
        for bad in ([rows[0]], [rows[1]], [rows[0],(8,len(a)+1,len(data),48000,24000)]):
            with patch.object(p,"split_opus_links",return_value=bad), self.assertRaisesRegex(
                    p.OpusTimelineError,"topology_unqualified"):
                p.certify_opus(data,measure=measure)

    def test_existing_real_fixture_structure_binds_preskip_and_eos(self):
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / 'experiments/mediainfo/fixtures/audio-admission/opus-eos.ogg'
        data = path.read_bytes()
        self.assertEqual(p.certify_opus(data, measure=lambda span, channels, expected: 33600), 700)
        for malformed in (data[:-1], data + b'garbage'):
            with self.assertRaisesRegex(p.OpusTimelineError, 'topology_unqualified'):
                p.certify_opus(malformed, measure=lambda *_: 33600)

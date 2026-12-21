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

    def test_default_chained_reads_original_object_with_exact_span_offsets(self):
        first = head() + b'first\x00'
        second = head(preskip=120) + b'second\xff'
        data = first + second
        rows = [(31, 0, len(first), 48000, 33600),
                (32, len(first), len(data), 48000, 24000)]
        with patch.object(p, 'split_opus_links', return_value=rows), patch.object(
                p, '_measure', side_effect=lambda src, start, end, ch, samples: samples) as native:
            self.assertEqual(p.certify_opus(data), 1200)
        self.assertEqual(native.call_count, 2)
        for call, (_, start, end, _, samples) in zip(native.call_args_list, rows, strict=True):
            self.assertIs(call.args[0], data)
            self.assertEqual(call.args[1:], (start, end, 1, samples))

    def test_native_reads_original_pointer_and_frees_it_once(self):
        import ctypes as c
        from unittest.mock import Mock
        from types import SimpleNamespace
        data = b'not-the-link\x00' + head() + b'link\x00\xff' + b'not-the-link-tail'
        start, end = len(b'not-the-link\x00'), len(data) - len(b'not-the-link-tail')
        original = c.cast(c.c_char_p(data), c.c_void_p).value
        expected = 480
        events = []

        def opened(ptr, count, error):
            self.assertEqual(ptr.value, original + start)
            self.assertEqual(count, end - start)
            self.assertEqual(c.string_at(ptr, count), data[start:end])
            events.append('open')
            return 7

        def read(handle, pcm, count, link):
            self.assertEqual(handle, 7)
            self.assertEqual(c.string_at(original + start, end - start), data[start:end])
            c.cast(link, c.POINTER(c.c_int))[0] = 0
            events.append('read')
            return expected if events.count('read') == 1 else 0

        def free(handle):
            self.assertEqual(handle, 7)
            self.assertEqual(c.string_at(original + start, end - start), data[start:end])
            events.append('free')

        fake = SimpleNamespace(op_open_memory=Mock(side_effect=opened),
                               op_seekable=Mock(return_value=1), op_link_count=Mock(return_value=1),
                               op_channel_count=Mock(return_value=1), op_pcm_total=Mock(return_value=expected),
                               op_pcm_tell=Mock(side_effect=[0, expected]),
                               op_read_float=Mock(side_effect=read), op_free=Mock(side_effect=free))
        with patch.object(p, '_library', return_value=fake), patch.object(
                p.ctypes, 'create_string_buffer', side_effect=AssertionError('full-span copy')):
            self.assertEqual(p._measure(data, start, end, 1, expected), expected)
        self.assertEqual(events, ['open', 'read', 'read', 'free'])
        events.clear()
        fake.op_seekable.return_value = 0
        with patch.object(p, '_library', return_value=fake), self.assertRaisesRegex(
                p.OpusTimelineError, 'structure_mismatch'):
            p._measure(data, start, end, 1, expected)
        self.assertEqual(events, ['open', 'free'])
        with patch.object(p, '_library', side_effect=AssertionError('invalid span used native')):
            for lo,hi in ((-1,end),(end,start),(start,len(data)+1),(True,end)):
                with self.assertRaisesRegex(p.OpusTimelineError, 'byte_budget'):
                    p._measure(data,lo,hi,1,expected)

    def test_byte_allowance_is_only_for_opus(self):
        from pathlib import Path
        from api.services import media_inspector_ogg_structure as ogg
        path = Path(__file__).resolve().parents[1] / 'experiments/mediainfo/fixtures/audio-admission/opus-eos.ogg'
        data = path.read_bytes()
        self.assertEqual(ogg.MAX_BYTES, 4 * 1024**2)
        self.assertEqual(ogg.MAX_OPUS_BYTES, 25 * 1024**2)
        self.assertEqual(p.MAX_OPUS_BYTES, ogg.MAX_OPUS_BYTES)
        # Test branch selection without allocating a large blob in pure CI.
        with patch.object(ogg, 'MAX_BYTES', len(data)-1):
            self.assertEqual(ogg.split_opus_links(data)[0][4], 33600)
            for split in (ogg.split_vorbis_links, ogg.split_flac_links):
                with self.assertRaisesRegex(ogg.OggTopologyError, 'ogg_byte_budget'):
                    split(data)
        cap = len(data)-1
        with patch.object(p, 'MAX_OPUS_BYTES', cap), patch.object(
                p, 'split_opus_links', side_effect=AssertionError('oversize reached topology')):
            with self.assertRaisesRegex(p.OpusTimelineError, 'byte_budget'):
                p.certify_opus(data)
        with patch.object(p, 'MAX_OPUS_BYTES', cap), patch.object(
                p, '_library', side_effect=AssertionError('oversize reached native library')):
            with self.assertRaisesRegex(p.OpusTimelineError, 'byte_budget'):
                p._measure(data, 0, len(data), 1, 33600)

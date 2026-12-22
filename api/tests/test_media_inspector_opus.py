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
        links = [(7,0,len(data),48000,46080,3)]  # EOS 46,392, pre-skip 312.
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
        def ok(pieces, tell, expected=960, budget=3):
            it=iter(pieces)
            return p._decode_count(lambda:next(it),lambda:tell,expected,call_budget=budget)
        self.assertEqual(ok([(480,0),(480,0),(0,-1)],960),960)
        for pieces,tell in (([(960,0),(0,-1)],959), ([(859,0),(0,-1)],859),
                            ([(961,0)],961), ([(960,1)],960), ([(-3,0)],0)):
            with self.assertRaises(p.OpusTimelineError):
                ok(pieces,tell)
        with self.assertRaisesRegex(p.OpusTimelineError,"call_budget"):
            ok([(240,0),(240,0),(480,0)],960,budget=2)

    def test_packet_sized_buffer_fits_fixed_packet_read_budget(self):
        # One valid 120 ms packet at 48 kHz fits the fixed PCM buffer.
        self.assertEqual(p.FRAMES, 5760)
        self.assertEqual(p.FRAMES * 2 * 4, 46_080)  # stereo float32 bytes
        def decode(pieces, tell, expected, budget=2):
            it = iter(pieces)
            return p._decode_count(lambda: next(it), lambda: tell, expected, call_budget=budget)
        self.assertEqual(decode([(5760, 0), (0, -1)], 5760, 5760), 5760)
        with self.assertRaisesRegex(p.OpusTimelineError, "call_budget"):
            decode([(4096, 0), (1664, 0), (0, -1)], 5760, 5760)
        for pieces, tell, expected in (
                ([(5761, 0)], 5761, 5761),
                ([(5760, 0), (0, -1)], 5759, 5760),
                ([(5760, 1)], 5760, 5760)):
            with self.assertRaisesRegex(p.OpusTimelineError, "decoded_count_mismatch"):
                decode(pieces, tell, expected)

    def test_preskip_does_not_reduce_eight_hour_playback_cap(self):
        from api.services import media_inspector_ogg_structure as ogg

        def page(seq, flags, granule, payload):
            # CRC-valid structural test only: never claims native decode of
            # the deliberately tiny synthetic payload and huge granule.
            raw = (b"OggS" + bytes((0, flags))
                   + granule.to_bytes(8, "little", signed=True)
                   + (7).to_bytes(4, "little") + seq.to_bytes(4, "little")
                   + bytes(4) + bytes((1, len(payload))) + payload)
            return raw[:22] + ogg.ogg_crc(raw).to_bytes(4, "little") + raw[26:]
        maximum = 48_000 * 28_800
        self.assertEqual(ogg.MAX_SECONDS, 28_800)
        for preskip in (0, 312, 65535):
            initial = page(0, 2, 0, head(preskip=preskip)[28:])
            tags = page(1, 0, 0, b"OpusTags" + bytes(8))
            for decoded in (maximum - 1, maximum):
                data = initial + tags + page(2, 4, preskip + decoded, b"x")
                with self.subTest(preskip=preskip, decoded=decoded):
                    self.assertEqual(ogg.split_opus_links(data)[0][4], decoded)
                    self.assertEqual(p.certify_opus(
                        data, measure=lambda span, channels, expected: expected),
                        Fraction(decoded, 48))
            outside = initial + tags + page(2, 4, preskip + maximum + 1, b"x")
            with self.subTest(preskip=preskip, decoded=maximum + 1):
                with self.assertRaisesRegex(ogg.OggTopologyError, "ogg_granule"):
                    ogg.split_opus_links(outside)
                with self.assertRaisesRegex(p.OpusTimelineError, "topology_unqualified"):
                    p.certify_opus(outside, measure=lambda *_: self.fail("invalid native input"))

    def test_packet_budget_counts_verified_continuations_and_many_opus_pages(self):
        import time
        from api.services import media_inspector_ogg_structure as ogg

        def page(seq, flags, granule, laces, payload):
            self.assertEqual(sum(laces), len(payload))
            raw = (b"OggS" + bytes((0, flags))
                   + granule.to_bytes(8, "little", signed=True)
                   + (7).to_bytes(4, "little") + seq.to_bytes(4, "little")
                   + bytes(4) + bytes((len(laces),)) + bytes(laces) + payload)
            return raw[:22] + ogg.ogg_crc(raw).to_bytes(4, "little") + raw[26:]
        preskip = 312
        initial = page(0, 2, 0, [19], head(preskip=preskip)[28:])
        # A metadata packet spanning two pages is one slot, not two.
        initial += page(1, 0, -1, [255], b"OpusTags" + bytes(247))
        initial += page(2, 1, 0, [0], b"")
        n = 8200
        body = b"".join(page(i+3, 4 if i==n-1 else 0, (i+1)*960,
                             [1], b"x") for i in range(n))
        data = initial+body
        expected = n*960 - preskip
        self.assertGreater(n, ogg.MAX_PAGES)
        self.assertEqual(ogg.split_opus_links(data, packet_bounds=True),
                         ((7, 0, len(data), 48000, expected, n+2),))
        self.assertEqual(ogg.split_opus_links(data),
                         ((7, 0, len(data), 48000, expected),))
        self.assertEqual(p.certify_opus(
            data, measure=lambda span, channels, samples: expected),
            Fraction(expected, 48))
        # The budget proof never bypasses CRC, truncation or deadline.
        for bad in (data[:-1], data[:-1] + b"y"):
            with self.assertRaisesRegex(ogg.OggTopologyError, "ogg_(crc|truncated)"):
                ogg.split_opus_links(bad, packet_bounds=True)
        with self.assertRaisesRegex(ogg.OggTopologyError, "ogg_topology_deadline"):
            ogg.split_opus_links(data, packet_bounds=True, deadline=time.monotonic()-1)
        with self.assertRaisesRegex(ogg.OggTopologyError, "ogg_topology_cpu_budget"):
            ogg.split_opus_links(data, packet_bounds=True, cpu_deadline=-1)
        with self.assertRaisesRegex(p.OpusTimelineError, "media_audio_opus_cpu_budget"):
            p.certify_opus(data, cpu_deadline=-1)

    def test_only_opus_uses_byte_derived_page_cap(self):
        from pathlib import Path
        from api.services import media_inspector_ogg_structure as ogg
        path = Path(__file__).resolve().parents[1] / 'experiments/mediainfo/fixtures/audio-admission'
        opus = (path / 'opus-eos.ogg').read_bytes()
        vorbis = (path / 'vorbis-eos.ogg').read_bytes()
        flac = (path / 'flac-ogg-single.ogg').read_bytes()
        with patch.object(ogg, "MAX_PAGES", 1):
            self.assertEqual(ogg.split_opus_links(opus)[0][4], 33600)
            for split, data in ((ogg.split_vorbis_links, vorbis),
                                (ogg.split_flac_links, flac)):
                with self.assertRaisesRegex(ogg.OggTopologyError, "ogg_page_budget"):
                    split(data)

    def test_data_derived_decode_count_and_deadline_fail_closed(self):
        import time
        from api.services.media_inspector_backend import decoder_diagnostic, receive_diagnostic
        # Pure work-bound arithmetic; native EOF and exact samples are tested
        # separately. A real longer source can have >400k packet slots.
        packet_count = 400_002
        expected = 120 * packet_count
        i = 0
        def read():
            nonlocal i
            i += 1
            return (120, 0) if i <= packet_count else (0, -1)
        self.assertEqual(p._decode_count(
            read, lambda: expected, expected, call_budget=packet_count+1), expected)
        self.assertEqual(i, packet_count+1)
        for invalid in (0, True, p.MAX_OPUS_BYTES//2+2):
            with self.assertRaisesRegex(p.OpusTimelineError, "call_budget"):
                p._decode_count(lambda: self.fail("unbounded read"), lambda: 0,
                                expected, call_budget=invalid)
        with self.assertRaisesRegex(p.OpusTimelineError, "media_audio_opus_deadline") as exc:
            p._decode_count(lambda: self.fail("expired deadline read"), lambda: 0,
                            expected, call_budget=4, deadline=time.monotonic()-1)
        self.assertEqual(receive_diagnostic(decoder_diagnostic(exc.exception)),
                         "media_audio_opus_deadline")
        with self.assertRaisesRegex(p.OpusTimelineError, "media_audio_opus_cpu_budget") as exc:
            p._decode_count(lambda: self.fail("expired CPU budget read"), lambda: 0,
                            expected, call_budget=4, cpu_deadline=time.process_time()-1)
        self.assertEqual(receive_diagnostic(decoder_diagnostic(exc.exception)),
                         "media_audio_opus_cpu_budget")
        data = head() + b"link"
        for invalid in (True, 2, len(data)//2+1):
            with patch.object(p, "_library", side_effect=AssertionError("invalid budget reached native")):
                with self.assertRaisesRegex(p.OpusTimelineError, "call_budget"):
                    p._measure(data, 0, len(data), 1, 480, invalid)

    def test_link_partition_and_measurement_do_not_allow_bypass(self):
        a=head()+b"first"
        b=head(preskip=120)+b"second"
        data=a+b
        rows=[(7,0,len(a),48000,46080,3),(8,len(a),len(data),48000,24000,5)]
        def measure(span,channels,expected):
            self.assertIn(span,(a,b))
            self.assertEqual(channels,1)
            return expected
        with patch.object(p,"split_opus_links",return_value=rows):
            self.assertEqual(p.certify_opus(data,measure=measure),1460)
            with self.assertRaisesRegex(p.OpusTimelineError,"decoded_count_mismatch"):
                p.certify_opus(data,measure=lambda *_:46079)
        for bad in ([rows[0]], [rows[1]], [rows[0],(8,len(a)+1,len(data),48000,24000,5)]):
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
        rows = [(31, 0, len(first), 48000, 33600, 3),
                (32, len(first), len(data), 48000, 24000, 5)]
        with patch.object(p, 'split_opus_links', return_value=rows), patch.object(
                p, '_measure', side_effect=lambda src, start, end, ch, samples, packets, **kw: samples) as native:
            self.assertEqual(p.certify_opus(data), 1200)
        self.assertEqual(native.call_count, 2)
        for call, (_, start, end, _, samples, packets) in zip(native.call_args_list, rows, strict=True):
            self.assertIs(call.args[0], data)
            self.assertEqual(call.args[1:], (start, end, 1, samples, packets))
            self.assertEqual(call.kwargs, {"deadline": None, "cpu_deadline": None})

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
        # Pure pointer-lifetime test uses the reference contract. The exact
        # native-image trial exercises the real batch helper, not this mock.
        def reference(handle, read, tell, frames, expected, **limits):
            self.assertEqual(len(frames), p.FRAMES)
            logical = c.c_int(-1)
            def next_read():
                logical.value = -1
                got = read(handle, frames, len(frames), c.byref(logical))
                return got, logical.value
            return p._decode_count(next_read, lambda: tell(handle), expected, **limits)

        with patch.object(p, '_library', return_value=fake), patch.object(
                p, '_decode_batches', side_effect=reference), patch.object(
                p.ctypes, 'create_string_buffer', side_effect=AssertionError('full-span copy')):
            self.assertEqual(p._measure(data, start, end, 1, expected, 3), expected)
        self.assertEqual(events, ['open', 'read', 'read', 'free'])
        events.clear()
        fake.op_seekable.return_value = 0
        with patch.object(p, '_library', return_value=fake), self.assertRaisesRegex(
                p.OpusTimelineError, 'structure_mismatch'):
            p._measure(data, start, end, 1, expected, 3)
        self.assertEqual(events, ['open', 'free'])
        with patch.object(p, '_library', side_effect=AssertionError('invalid span used native')):
            for lo,hi in ((-1,end),(end,start),(start,len(data)+1),(True,end)):
                with self.assertRaisesRegex(p.OpusTimelineError, 'byte_budget'):
                    p._measure(data,lo,hi,1,expected,3)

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
                p._measure(data, 0, len(data), 1, 33600, 3)

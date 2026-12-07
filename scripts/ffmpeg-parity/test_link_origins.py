import copy
import unittest

from link_origins import package_origins, reconcile


class ArchiveOriginsTest(unittest.TestCase):
    def setUp(self):
        self.hashes = {"ffmpeg": "a" * 64, "ffprobe": "b" * 64}
        self.packages = package_origins(
            "P:freetype-static\nV:2.14.3-r0\no:freetype\n\n"
            "P:brotli-static\nV:1.2.1-r0\no:brotli\n"
        )
        self.versions = {"ffmpeg": "9.0.3", "libjxl": "0.11.2",
                         "libfreetype": "26.6.20", "libfdk-aac": "2.0.3"}
        def archive(name, owner=None):
            return {"name": name, "apkOwner": owner, "sha256": "c" * 64, "members": 1}
        self.receipts = {
            "ffmpeg": {"binarySha256": self.hashes["ffmpeg"], "archives": [
                archive("libavcodec.a"), archive("libfreetype.a", "freetype-static-2.14.3-r0"),
                archive("libhwy.a"), archive("libbrotlidec.a", "brotli-static-1.2.1-r0"),
            ]},
            "ffprobe": {"binarySha256": self.hashes["ffprobe"], "archives": [archive("libavcodec.a")]},
        }

    def test_linked_and_correct_upstream_freetype_version(self):
        result = reconcile(self.versions, self.packages, self.receipts, self.hashes)
        includes = {(a["name"], a["version"]) for a in result["linked"]}
        self.assertIn(("freetype", "2.14.3-r0"), includes)
        self.assertIn(("brotli", "1.2.1-r0"), includes)
        self.assertIn(("highway", "1.2.0"), includes)
        self.assertNotIn(("libfdk-aac", "2.0.3"), includes)
        self.assertNotIn(("libfreetype", "26.6.20"), includes)
        self.assertTrue(result["coverageComplete"])

    def test_split_sources_require_their_version(self):
        from link_origins import normalized
        for archive, origin, version in (
            ("libopenjp2.a", "libopenjpeg", "2.5.4"), ("libsharpyuv.a", "libwebp", "1.6.0"),
            ("libtheoraenc.a", "libtheora", "1.2.0"), ("libwebpmux.a", "libwebp", "1.6.0"),
            ("libxvidcore.a", "libxvid", "1.3.7"),
        ):
            row = {"name": archive, "sha256": "d" * 64, "apkOwner": None, "members": 1}
            self.assertIsNone(normalized(row, {}, {}))
            actual = normalized(row, {}, {origin: version})
            self.assertEqual((actual["name"], actual["version"]), (origin, version))

    def test_unmapped_archive_is_not_green(self):
        copied = copy.deepcopy(self.receipts)
        copied["ffmpeg"]["archives"].append(
            {"name": "libunknown.a", "apkOwner": None, "sha256": "d" * 64, "members": 1}
        )
        result = reconcile(self.versions, self.packages, copied, self.hashes)
        self.assertFalse(result["coverageComplete"])
        self.assertEqual(result["unresolved"][0]["archive"], "libunknown.a")

    def test_known_alpine_archive_cannot_fall_back_to_pkgconfig_version(self):
        copied = copy.deepcopy(self.receipts)
        copied["ffmpeg"]["archives"][1]["apkOwner"] = None
        result = reconcile(self.versions, self.packages, copied, self.hashes)
        self.assertFalse(result["coverageComplete"])
        self.assertEqual(result["unresolved"][0]["archive"], "libfreetype.a")

    def test_expats_and_mismatched_binary_are_errors(self):
        copied = copy.deepcopy(self.receipts)
        copied["ffprobe"]["archives"][0]["name"] = "libexpat.a"
        with self.assertRaisesRegex(ValueError, "Expat archive"):
            reconcile(self.versions, self.packages, copied, self.hashes)
        with self.assertRaisesRegex(ValueError, "shipped binary"):
            reconcile(self.versions, self.packages, self.receipts, self.hashes | {"ffmpeg": "e" * 64})


if __name__ == "__main__":
    unittest.main()

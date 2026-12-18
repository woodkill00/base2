from pathlib import Path
import unittest
from scripts.python.media_reference_paths import (
    APPROVED_003, LEGACY_003, LOGICAL_003, PROJECT, STATE, expected_media_frame_name,
)

class ExactPathTest(unittest.TestCase):
    def setUp(self):
        self.env = "a"*64
        self.binding = dict(project=PROJECT,state=STATE,environmentHash=self.env)
        self.default=Path(f"sequence-{STATE}-{PROJECT}-linux.json")
        self.exact=Path(f"sequence-{STATE}-env-{self.env}-{PROJECT}-linux.json")

    def test_preserves_default(self):
        expected=f"sequence-media-library-003-{PROJECT}-linux.png"
        self.assertEqual(expected_media_frame_name(self.default,self.binding,LOGICAL_003,LEGACY_003), expected)
        self.assertEqual(expected_media_frame_name(self.exact,self.binding,LOGICAL_003,LEGACY_003), expected)
        self.assertEqual(expected_media_frame_name(self.default,self.binding,LOGICAL_003,APPROVED_003), expected)

    def test_only_approved_003_uses_scoped_name(self):
        scoped=f"sequence-media-library-003-env-{self.env}-{PROJECT}-linux.png"
        self.assertEqual(expected_media_frame_name(self.exact,self.binding,LOGICAL_003,APPROVED_003),scoped)
        self.assertNotIn("-env-",expected_media_frame_name(self.exact,self.binding,"sequence-media-library-002.png",APPROVED_003))

    def test_foreign_environment_is_not_an_override(self):
        foreign=Path(self.exact.name.replace(self.env,"b"*64))
        with self.assertRaisesRegex(ValueError, "scope-mismatch"):
            expected_media_frame_name(foreign,self.binding,LOGICAL_003,APPROVED_003)

    def test_invalid_image_name_rejected(self):
        for name in ("../"+LOGICAL_003, "sequence-media-picker-003.png", "sequence-media-library-3.png"):
            with self.assertRaises(ValueError):
                expected_media_frame_name(self.exact,self.binding,name,APPROVED_003)

if __name__ == "__main__":
    unittest.main()

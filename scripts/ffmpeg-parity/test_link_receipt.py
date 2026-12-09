import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from link_receipt import build_receipt, digest, linked_members


class EvidenceTest(unittest.TestCase):
    def test_missing_memory_map_stops(self):
        with self.assertRaises(ValueError):
            linked_members("Archive member included to satisfy reference\nlibpretend.a(never.o)")

    def test_ignore_discarded_and_unallocated(self):
        sample = (
            "Discarded input sections\n .text 0x0000 0x20 discarded.a(d.o)\n"
            "Linker script and memory map\n"
            ".text 0x100 0x60\n .text.keep 0x100 0x50 kept.a(k.o)\n"
            " .text.zero 0x150 0x0 empty.a(e.o)\n"
            ".comment 0x0 0x10\n .comment 0x0 0x10 debug.a(x.o)\n"
        )
        self.assertEqual(linked_members(sample), {"kept.a": {"k.o"}})

    @unittest.skipUnless(shutil.which("cc") and shutil.which("ar"), "GNU toolchain required")
    def test_actual_map_distinguishes_transitive_from_unused(self):
        def run(*argv):
            subprocess.run(argv, cwd=work, capture_output=True, check=True, timeout=15)

        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            sources = {
                "main": "extern int outer(void); int main(void) { return outer() != 2; }",
                "used": "extern int helper(void); int outer(void) { return helper(); }",
                "transitive": "int helper(void) { return 2; }",
                "unused": "int invisible(void) { return 1; }",
            }
            for name, content in sources.items():
                (work / f"{name}.c").write_text(content)
                run("cc", "-ffunction-sections", "-c", f"{name}.c", "-o", f"{name}.o")
                if name != "main":
                    run("ar", "rcs", f"lib{name}.a", f"{name}.o")
            run("cc", "-Wl,--gc-sections,-Map,fixture.map", "main.o", "-L.", "-lused", "-ltransitive",
                "-lunused", "-o", "fixture")
            run("./fixture")
            receipt = build_receipt(work / "fixture.map", work / "fixture", work, apk=False)
            names = {item["name"] for item in receipt["archives"]}
            self.assertTrue({"libused.a", "libtransitive.a"} <= names)
            self.assertNotIn("libunused.a", names)
            self.assertEqual(receipt["binarySha256"], digest(work / "fixture"))
            self.assertNotIn(str(work), json.dumps(receipt))


if __name__ == "__main__":
    unittest.main()

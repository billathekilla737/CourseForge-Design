"""The Word and PowerPoint viewer shipped with the page stays local and intact."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "courseforge" / "web"
OOXML = WEB / "vendor" / "ooxml"


class TheViewerIsVendored(unittest.TestCase):
    def test_both_bundles_are_present(self):
        dist = OOXML / "dist"
        for kind in ("docx", "pptx"):
            self.assertTrue((dist / f"{kind}.mjs").is_file(), kind)
            wasm = dist / f"{kind}_parser_bg.wasm"
            self.assertTrue(wasm.is_file(), kind)
            self.assertGreater(wasm.stat().st_size, 100_000)
            self.assertEqual(wasm.read_bytes()[:4], b"\x00asm")
        notice = (OOXML / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", notice)
        self.assertIn("Yuki Yokotani", notice)

    def test_every_relative_import_is_shipped(self):
        """dist/ is a trimmed copy. A module it imports that was left out is a
        viewer that fails the first time somebody opens a deck."""
        dist = OOXML / "dist"
        pat = re.compile(r"""(?:from|import)\s*\(?\s*["'](\.{1,2}/[^"']+)["']""")
        for mod in dist.rglob("*.*js"):
            for ref in pat.findall(mod.read_text(encoding="utf-8")):
                self.assertTrue((mod.parent / ref).resolve().is_file(),
                                f"{mod.name} imports {ref}, which is not vendored")

    def test_our_page_does_not_ask_for_remote_fonts(self):
        """The viewer library can load fonts from Google. We give it no font
        source at all, and the page may not connect anywhere but itself."""
        page = (WEB / "js" / "officeview.js").read_text(encoding="utf-8")
        self.assertIn("fonts: []", page)
        self.assertNotIn("googleFonts", page)
        self.assertNotIn("fonts.googleapis", page)
        server = (WEB.parents[1] / "courseforge" / "server.py").read_text(encoding="utf-8")
        self.assertIn("connect-src 'self'", server)


if __name__ == "__main__":
    unittest.main()

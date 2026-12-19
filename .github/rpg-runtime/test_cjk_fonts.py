"""Validate the bundled CJK fallback font coverage patch in mkxp-z."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


RECIPE = Path(__file__).resolve().parent
ROOT = RECIPE.parents[1]


def module():
    spec = importlib.util.spec_from_file_location("cjk_fonts", RECIPE / "patch-cjk-fonts.py")
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class CjkFontPatchTests(unittest.TestCase):
    def test_unknown_or_already_patched_sources_fail_closed(self):
        patch = module()
        source = (ROOT / "mkxp-z/src/display/font.cpp").read_text(encoding="utf-8")
        for invalid in (source.replace(patch.ANCHOR, ""), patch.patch_font(source)):
            with self.assertRaisesRegex(ValueError, "MKXP_CJK_FONT_SOURCE_INVALID"):
                patch.patch_font(invalid)

    def test_bundled_cjk_fallback_matches_standard_os_families_and_rejects_unknown(self):
        patch = module()
        source = (ROOT / "mkxp-z/src/display/font.cpp").read_text(encoding="utf-8")
        patched = patch.patch_font(source)
        match = re.search(
            r"#ifdef MKXPZ_CJK_FONT\n(static bool bundledCjkFallbackCovers[\s\S]*?\n\})\n#endif",
            patched,
        )
        self.assertIsNotNone(match)
        harness = (
            "#include <algorithm>\n"
            "#include <cassert>\n"
            "#include <cctype>\n"
            "#include <string>\n"
            + match.group(1)
            + "\n"
            "int main() {\n"
            '  assert(bundledCjkFallbackCovers("\\xe9\\xbb\\x91\\xe4\\xbd\\x93"));\n'  # 黑体
            '  assert(bundledCjkFallbackCovers("\\xe5\\xbe\\xae\\xe8\\xbd\\xaf\\xe9\\x9b\\x85\\xe9\\xbb\\x91"));\n'  # 微软雅黑
            '  assert(bundledCjkFallbackCovers("SimHei"));\n'
            '  assert(bundledCjkFallbackCovers("MS PGothic"));\n'
            '  assert(bundledCjkFallbackCovers("\\xef\\xbc\\xad\\xef\\xbc\\xb3 \\xef\\xbc\\xb0\\xe3\\x82\\xb4\\xe3\\x82\\xb7\\xe3\\x83\\x83\\xe3\\x82\\xaf"));\n'  # ＭＳ Ｐゴシック
            '  assert(bundledCjkFallbackCovers("\\xe3\\x83\\xa1\\xe3\\x82\\xa4\\xe3\\x83\\xaa\\xe3\\x82\\xaa"));\n'  # メイリオ
            '  assert(bundledCjkFallbackCovers("VL Gothic"));\n'
            '  assert(bundledCjkFallbackCovers("ARIAL"));\n'
            '  assert(!bundledCjkFallbackCovers(""));\n'
            '  assert(!bundledCjkFallbackCovers("CustomMissingFont123"));\n'
            "  return 0;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "check.cpp"
            exe = Path(temporary) / "check"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_per_glyph_fallback_patches_all_display_sources_and_fails_closed(self):
        patch = module()
        cases = (
            ("mkxp-z/src/display/font.h", patch.patch_font_header, "MKXP_CJK_FONT_HEADER_INVALID", "getBundledFont"),
            ("mkxp-z/src/display/bitmap.h", patch.patch_bitmap_header, "MKXP_CJK_BITMAP_HEADER_INVALID", "FT_Face fallback"),
            ("mkxp-z/src/display/bitmap.cpp", patch.patch_bitmap, "MKXP_CJK_BITMAP_SOURCE_INVALID", "resolveGlyphFont"),
        )
        for rel, fn, err, marker in cases:
            src = (ROOT / rel).read_text(encoding="utf-8")
            patched = fn(src)
            self.assertIn(marker, patched)
            with self.assertRaisesRegex(ValueError, err):
                fn(patched)
        font_src = (ROOT / "mkxp-z/src/display/font.cpp").read_text(encoding="utf-8")
        patched_font = patch.patch_font(font_src)
        self.assertIn("SharedFontState::getBundledFont", patched_font)
        self.assertIn("Font::getFallbackSdlFont", patched_font)


if __name__ == "__main__":
    unittest.main()

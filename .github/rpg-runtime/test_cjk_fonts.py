"""Validate the bundled CJK fallback font coverage patch in mkxp-z."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest


RECIPE = Path(__file__).resolve().parent
ROOT = RECIPE.parents[1]


def _make_minimal_format12_ttf(codepoints: tuple[int, ...] = (0x3400, 0x4F60, 0x20BB7)) -> bytes:
    """Build a minimal valid TrueType font with Format-12 cmap covering BMP + SMP codepoints."""
    upem = 1000
    ascender = 880
    descender = -120
    num_glyphs = 2  # glyph 0 (.notdef) + glyph 1 (filled square)

    # Simple square glyph: 1 contour, 4 on-curve points forming a 700x700 box (0 instructions, 2-byte deltas)
    glyf_square = (
        struct.pack(">hhhhhHH", 1, 100, 0, 800, 700, 3, 0)
        + bytes([0x01, 0x01, 0x01, 0x01])
        + struct.pack(">hhhh", 100, 700, 0, -700)
        + struct.pack(">hhhh", 0, 0, 700, 0)
    )
    if len(glyf_square) % 4:
        glyf_square += b"\x00" * (4 - len(glyf_square) % 4)

    # loca (short format, offsets / 2): glyph 0 empty [0..0], glyph 1 [0..len]
    loca = struct.pack(">HHH", 0, 0, len(glyf_square) // 2)
    glyf = glyf_square

    # head (54 bytes)
    head = struct.pack(
        ">IIIIHHQQhhhhHHhhh",
        0x00010000, 0x00010000, 0, 0x5F0F3CF5,
        0x000B, upem,
        0, 0,
        0, descender, 1000, ascender,
        0, 8, 2, 0, 0,
    )
    # hhea (36 bytes)
    hhea = struct.pack(
        ">IhhhHhhhhhhhhhhhhhhH",
        0x00010000, ascender, descender, 0,
        upem, 0, 0, 1000, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, num_glyphs,
    )
    # maxp v1.0 (32 bytes)
    maxp = struct.pack(">IHHHHHHHHHHHHHH", 0x00010000, num_glyphs, 4, 1, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    # hmtx: (advanceWidth, lsb) * 2
    hmtx = struct.pack(">HhHh", upem, 0, upem, 100)
    # post v3.0 (32 bytes)
    post = struct.pack(">IIhhIIIII", 0x00030000, 0, -100, 50, 0, 0, 0, 0, 0)
    # OS/2 v3 (96 bytes) - required by mkxp-z calc_ppem_for_height
    os2 = (
        struct.pack(">HhHHHhhhhhhhhhhh", 3, upem, 400, 5, 0, 650, 600, 0, 75, 650, 600, 0, 350, 50, 300, 0)
        + bytes(10)  # panose
        + struct.pack(">IIII", 0, 0, 0, 0)
        + b"RTRM"
        + struct.pack(">HHHhhhHHIIhh", 0x0040, 0x0020, 0xFFFF, ascender, descender, 0, ascender, -descender, 0, 0, 500, 700)
        + struct.pack(">HHH", 0, 0x0020, 0)
    )
    # cmap: 1 subtable (platform=3, encoding=10, Format 12)
    groups = sorted(set(codepoints))
    fmt12 = struct.pack(">HHIII", 12, 0, 16 + 12 * len(groups), 0, len(groups))
    for cp in groups:
        fmt12 += struct.pack(">III", cp, cp, 1)
    cmap = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 10, 12) + fmt12

    tables = {
        b"OS/2": os2,
        b"cmap": cmap,
        b"glyf": glyf,
        b"head": head,
        b"hhea": hhea,
        b"hmtx": hmtx,
        b"loca": loca,
        b"maxp": maxp,
        b"post": post,
    }
    tags = sorted(tables.keys())
    num_tables = len(tags)
    search_range = 1
    entry_selector = 0
    while search_range * 2 <= num_tables:
        search_range *= 2
        entry_selector += 1
    search_range *= 16
    range_shift = num_tables * 16 - search_range

    header = struct.pack(">IHHHH", 0x00010000, num_tables, search_range, entry_selector, range_shift)
    offset = 12 + num_tables * 16
    directory = bytearray()
    body = bytearray()

    def checksum(data: bytes) -> int:
        padded = data + b"\x00" * ((4 - len(data) % 4) % 4)
        total = 0
        for i in range(0, len(padded), 4):
            total = (total + struct.unpack(">I", padded[i : i + 4])[0]) & 0xFFFFFFFF
        return total

    head_offset = 0
    for tag in tags:
        raw = tables[tag]
        if tag == b"head":
            head_offset = offset
        directory.extend(struct.pack(">4sIII", tag, checksum(raw), offset, len(raw)))
        body.extend(raw)
        pad = (4 - len(raw) % 4) % 4
        body.extend(b"\x00" * pad)
        offset += len(raw) + pad

    font = bytearray(header + directory + body)
    adj = (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF
    struct.pack_into(">I", font, head_offset + 8, adj)
    return bytes(font)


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
        self.assertIn("SharedFontState::getExternalFallbackFont", patched_font)
        self.assertIn("Font::getFallbackSdlFont", patched_font)
        self.assertIn("Font::getExternalFallbackSdlFont", patched_font)
        self.assertIn('std::getenv("RETROM_FALLBACK_FONT_PATH")', patched_font)

        # Verify composition with patch-startup.py in exact build-web.sh order
        startup_spec = importlib.util.spec_from_file_location("startup_patch", RECIPE / "patch-startup.py")
        startup_mod = importlib.util.module_from_spec(startup_spec)
        startup_spec.loader.exec_module(startup_mod)
        composed_font = patch.patch_font(startup_mod.patch_font_scan(startup_mod.patch_font(font_src)))
        self.assertIn("ensureExtFallbackLoaded", composed_font)
        self.assertIn("FT_New_Memory_Face(p->library, p->extFallbackData.data()", composed_font)

    def test_resolve_glyph_font_prefers_external_then_bundled_cjk_when_font_priority_enabled(self):
        patch = module()
        bitmap_src = (ROOT / "mkxp-z/src/display/bitmap.cpp").read_text(encoding="utf-8")
        patched = patch.patch_bitmap(bitmap_src)
        match = re.search(
            r'(extern "C" bool retrom_text_hook_font_priority[\s\S]*?static inline FT_Face resolveGlyphFont[\s\S]*?\n\})',
            patched,
        )
        self.assertIsNotNone(match)
        harness = (
            "#include <cassert>\n"
            "#include <cstdint>\n"
            "struct FakeFace { int id; };\n"
            "typedef FakeFace *FT_Face;\n"
            "static bool g_priority = false;\n"
            'extern "C" bool retrom_text_hook_font_priority(void) noexcept { return g_priority; }\n'
            "static FakeFace kPrimary{1}, kBundled{2}, kExternal{3};\n"
            "static uint32_t FT_Get_Char_Index(FT_Face face, uint32_t cp) {\n"
            "  if (face == &kPrimary) {\n"
            "    if (cp == 0x9F49 || cp == 0x3400 || cp == 0x20BB7 || cp == 0x266B) return 0;\n"
            "    return 1;\n"
            "  }\n"
            "  if (face == &kBundled) {\n"
            "    if (cp == 0x3400 || cp == 0x20BB7 || cp == 0x266B) return 0;\n"  # wqymicrohei misses Ext-A, 𠮷, ♫
            "    return 2;\n"
            "  }\n"
            "  if (face == &kExternal) {\n"
            "    if (cp == 0x10400) return 0;\n"  # simulate glyph absent from extFallback
            "    return 3;\n"
            "  }\n"
            "  return 0;\n"
            "}\n"
            + match.group(1)
            + "\n"
            "int main() {\n"
            "  // 1. font_priority = false: primary wins if present; extFallback -> bundled only on miss\n"
            "  g_priority = false;\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x4F60) == &kPrimary);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x9F49) == &kExternal);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, nullptr, 0x9F49) == &kBundled);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x20BB7) == &kExternal);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 'A') == &kPrimary);\n"
            "\n"
            "  // 2. font_priority = true + extFallback (NotoSansCJKsc-Regular.otf): extFallback wins for BMP/Ext-A/Ext-B/punct\n"
            "  g_priority = true;\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x4F60) == &kExternal);\n"   # 你 CJK Unified
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x95E8) == &kExternal);\n"   # 门
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x3400) == &kExternal);\n"   # 㐀 CJK Ext-A
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x20BB7) == &kExternal);\n"  # 𠮷 CJK Ext-B
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0xF900) == &kExternal);\n"   # CJK Compat
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x3010) == &kExternal);\n"   # 【 CJK Symbol
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0xFF01) == &kExternal);\n"   # ！ Fullwidth
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x2026) == &kExternal);\n"   # … Ellipsis
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x2014) == &kExternal);\n"   # — Em dash
            "  // Even when primary == bundled (XP/VX), extFallback still upgrades CJK/Ext-A/Ext-B!\n"
            "  assert(resolveGlyphFont(&kBundled, &kBundled, &kExternal, 0x4F60) == &kExternal);\n"
            "  assert(resolveGlyphFont(&kBundled, &kBundled, &kExternal, 0x3400) == &kExternal);\n"
            "  assert(resolveGlyphFont(&kBundled, &kBundled, &kExternal, 0x20BB7) == &kExternal);\n"
            "  // Non-CJK symbol missing in primary & bundled (♫ U+266B) rescued by extFallback\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 0x266B) == &kExternal);\n"
            "  // ASCII stays on primary\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, 'A') == &kPrimary);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, &kExternal, '0') == &kPrimary);\n"
            "\n"
            "  // 3. font_priority = true + extFallback == nullptr: gracefully falls back to bundled wqymicrohei\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, nullptr, 0x4F60) == &kBundled);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, nullptr, 0x95E8) == &kBundled);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, nullptr, 0x3010) == &kBundled);\n"
            "  assert(resolveGlyphFont(&kPrimary, &kBundled, nullptr, 0x20BB7) == &kPrimary);\n"
            "  assert(resolveGlyphFont(&kPrimary, nullptr, nullptr, 0x4F60) == &kPrimary);\n"
            "  return 0;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "check_priority.cpp"
            exe = Path(temporary) / "check_priority"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["g++", "-std=c++14", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Werror", str(cpp), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_ensure_ext_fallback_loader_handles_unset_corrupt_and_valid_fonts(self):
        patch = module()
        font_src = (ROOT / "mkxp-z/src/display/font.cpp").read_text(encoding="utf-8")
        patched = patch.patch_font(font_src)
        match = re.search(
            r"(\tbool extFallbackLoaded = false;[\s\S]*?\t\treturn true;\n\t\}\n)",
            patched,
        )
        self.assertIsNotNone(match)
        wqy_path = ROOT / "mkxp-z/assets/wqymicrohei.ttf"
        self.assertTrue(wqy_path.is_file())
        env_ext_font = os.environ.get("RETROM_TEST_EXT_FONT_PATH", "").strip()
        extra_ext_font = Path(env_ext_font) if env_ext_font else None
        has_ft = subprocess.run(["pkg-config", "--exists", "freetype2"]).returncode == 0
        ft_flags = (
            subprocess.check_output(["pkg-config", "--cflags", "--libs", "freetype2"], text=True).split()
            if has_ft
            else []
        )
        harness = (
            "#include <cassert>\n"
            "#include <cstdint>\n"
            "#include <cstdio>\n"
            "#include <cstdlib>\n"
            "#include <utility>\n"
            "#include <vector>\n"
            + (
                "#include <ft2build.h>\n"
                "#include FT_FREETYPE_H\n"
                "#include FT_GLYPH_H\n"
                "#include FT_STROKER_H\n"
                "#include FT_TRUETYPE_TABLES_H\n"
                if has_ft
                else ""
            )
            + "struct Loader {\n"
            + match.group(1)
            + "};\n"
            "int main(int argc, char **argv) {\n"
            "  assert(argc >= 5);\n"
            "  // Unset env var\n"
            '  unsetenv("RETROM_FALLBACK_FONT_PATH");\n'
            "  { Loader l; assert(!l.ensureExtFallbackLoaded()); assert(l.extFallbackData.empty()); }\n"
            "  // Empty env var\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", "", 1);\n'
            "  { Loader l; assert(!l.ensureExtFallbackLoaded()); }\n"
            "  // Nonexistent file\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", "/nonexistent/retrom-fallback.ttf", 1);\n'
            "  { Loader l; assert(!l.ensureExtFallbackLoaded()); }\n"
            "  // Truncated/too-small file (< 12 bytes)\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", argv[1], 1);\n'
            "  { Loader l; assert(!l.ensureExtFallbackLoaded()); }\n"
            "  // Corrupt >= 12 byte file: loader reads bytes, FreeType rejects, clear() disables retries\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", argv[2], 1);\n'
            "  {\n"
            "    Loader l;\n"
            "    assert(l.ensureExtFallbackLoaded());\n"
            + (
                "    FT_Library lib = nullptr; assert(FT_Init_FreeType(&lib) == 0);\n"
                "    FT_Face face = nullptr;\n"
                "    assert(FT_New_Memory_Face(lib, l.extFallbackData.data(), (FT_Long)l.extFallbackData.size(), 0, &face) != 0);\n"
                "    l.extFallbackData.clear();\n"
                "    assert(!l.ensureExtFallbackLoaded());\n"
                "    FT_Done_FreeType(lib);\n"
                if has_ft
                else ""
            )
            + "  }\n"
            "  // Valid bundled font (wqymicrohei.ttf) loads once and caches\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", argv[3], 1);\n'
            "  {\n"
            "    Loader l;\n"
            "    assert(l.ensureExtFallbackLoaded());\n"
            "    assert(l.extFallbackData.size() > 1000000);\n"
            "    assert(l.ensureExtFallbackLoaded());\n"
            + (
                "    FT_Library lib = nullptr; assert(FT_Init_FreeType(&lib) == 0);\n"
                "    FT_Face face = nullptr;\n"
                "    assert(FT_New_Memory_Face(lib, l.extFallbackData.data(), (FT_Long)l.extFallbackData.size(), 0, &face) == 0);\n"
                "    assert(FT_IS_SCALABLE(face));\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_OS2) != nullptr);\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_HHEA) != nullptr);\n"
                "    assert(FT_Get_Char_Index(face, 0x4F60) != 0);\n"
                "    FT_Done_Face(face);\n"
                "    FT_Done_FreeType(lib);\n"
                if has_ft
                else ""
            )
            + "  }\n"
            "  // Hermetic Format-12 Pan-CJK TTF (covers BMP 你, Ext-A 㐀, SMP Ext-B 𠮷)\n"
            '  setenv("RETROM_FALLBACK_FONT_PATH", argv[4], 1);\n'
            "  {\n"
            "    Loader l;\n"
            "    assert(l.ensureExtFallbackLoaded());\n"
            + (
                "    FT_Library lib = nullptr; assert(FT_Init_FreeType(&lib) == 0);\n"
                "    FT_Face face = nullptr;\n"
                "    assert(FT_New_Memory_Face(lib, l.extFallbackData.data(), (FT_Long)l.extFallbackData.size(), 0, &face) == 0);\n"
                "    assert(FT_IS_SCALABLE(face));\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_OS2) != nullptr);\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_HHEA) != nullptr);\n"
                "    assert(FT_Set_Char_Size(face, 0, 16 * 64, 0, 0) == 0);\n"
                "    for (uint32_t cp : { 0x4F60u, 0x3400u, 0x20BB7u }) {\n"
                "      assert(FT_Get_Char_Index(face, cp) != 0);\n"
                "      assert(FT_Load_Char(face, cp, FT_LOAD_DEFAULT | FT_LOAD_RENDER) == 0);\n"
                "      assert(face->glyph->bitmap.width > 0 && face->glyph->bitmap.rows > 0);\n"
                "    }\n"
                "    FT_Done_Face(face);\n"
                "    FT_Done_FreeType(lib);\n"
                if has_ft
                else ""
            )
            + "  }\n"
            + (
                "  if (argc >= 6) {\n"
                '    setenv("RETROM_FALLBACK_FONT_PATH", argv[5], 1);\n'
                "    Loader l;\n"
                "    assert(l.ensureExtFallbackLoaded());\n"
                "    FT_Library lib = nullptr; assert(FT_Init_FreeType(&lib) == 0);\n"
                "    FT_Face face = nullptr;\n"
                "    assert(FT_New_Memory_Face(lib, l.extFallbackData.data(), (FT_Long)l.extFallbackData.size(), 0, &face) == 0);\n"
                "    assert(FT_IS_SCALABLE(face));\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_OS2) != nullptr);\n"
                "    assert(FT_Get_Sfnt_Table(face, FT_SFNT_HHEA) != nullptr);\n"
                "    assert(FT_Set_Char_Size(face, 0, 16 * 64, 0, 0) == 0);\n"
                "    for (uint32_t cp : { 0x4F60u, 0x3400u, 0x9F49u, 0x20BB7u }) {\n"
                "      assert(FT_Get_Char_Index(face, cp) != 0);\n"
                "      assert(FT_Load_Char(face, cp, FT_LOAD_DEFAULT | FT_LOAD_RENDER) == 0);\n"
                "      assert(face->glyph->bitmap.width > 0 && face->glyph->bitmap.rows > 0);\n"
                "      assert(FT_Load_Char(face, cp, FT_LOAD_DEFAULT | FT_LOAD_TARGET_NORMAL) == 0);\n"
                "      FT_Glyph g = nullptr; assert(FT_Get_Glyph(face->glyph, &g) == 0);\n"
                "      FT_Stroker st = nullptr; assert(FT_Stroker_New(lib, &st) == 0);\n"
                "      FT_Stroker_Set(st, 64, FT_STROKER_LINECAP_ROUND, FT_STROKER_LINEJOIN_ROUND, 0);\n"
                "      assert(FT_Glyph_Stroke(&g, st, 1) == 0);\n"
                "      FT_Stroker_Done(st);\n"
                "      assert(FT_Glyph_To_Bitmap(&g, FT_RENDER_MODE_NORMAL, nullptr, true) == 0);\n"
                "      FT_Done_Glyph(g);\n"
                "    }\n"
                "    FT_Done_Face(face);\n"
                "    FT_Done_FreeType(lib);\n"
                "  }\n"
                if has_ft
                else ""
            )
            + "  return 0;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            tiny = tmp / "tiny.ttf"
            tiny.write_bytes(b"short")
            corrupt = tmp / "corrupt.ttf"
            corrupt.write_bytes(b"NOT_A_VALID_FONT_HEADER_1234567890")
            fmt12_ttf = tmp / "fmt12.ttf"
            fmt12_ttf.write_bytes(_make_minimal_format12_ttf())
            cpp = tmp / "check_loader.cpp"
            exe = tmp / "check_loader"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["g++", "-std=c++14", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Werror", str(cpp), *ft_flags, "-o", str(exe)],
                check=True,
            )
            args = [str(exe), str(tiny), str(corrupt), str(wqy_path), str(fmt12_ttf)]
            if extra_ext_font and extra_ext_font.is_file():
                args.append(str(extra_ext_font))
            subprocess.run(args, check=True)


if __name__ == "__main__":
    unittest.main()

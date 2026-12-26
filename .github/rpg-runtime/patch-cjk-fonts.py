"""Report standard OS CJK/system font families as available when MKXPZ_CJK_FONT is bundled."""

from __future__ import annotations

import argparse
from pathlib import Path


ANCHOR = (
    "bool Font::doesExist(const char *name)\n"
    "{\n"
    "\tif (!name)\n"
    "\t\treturn false;\n"
    "\n"
    "\treturn shState->fontState().fontPresent(name);\n"
    "}\n"
)

FALLBACK_FAMILIES = (
    # Simplified & Traditional Chinese standard system fonts
    "simhei",
    "simsun",
    "nsimsun",
    "microsoft yahei",
    "kaiti",
    "fangsong",
    "microsoft jhenghei",
    "pmingliu",
    "mingliu",
    "dfkai-sb",
    "noto sans cjk sc",
    "noto sans cjk tc",
    "wenquanyi micro hei",
    "黑体",
    "黑體",
    "宋体",
    "新宋体",
    "微软雅黑",
    "楷体",
    "楷体_gb2312",
    "仿宋",
    "仿宋_gb2312",
    "微軟正黑體",
    "新細明體",
    "細明體",
    "標楷體",
    "思源黑体",
    "文泉驿微米黑",
    # Japanese standard system & RGSS fonts
    "ms gothic",
    "ms pgothic",
    "ms ui gothic",
    "ms mincho",
    "ms pmincho",
    "meiryo",
    "meiryo ui",
    "yu gothic",
    "yu mincho",
    "vl gothic",
    "vl pgothic",
    "umeplus gothic",
    "umeplus p gothic",
    "ipaexgothic",
    "ipagothic",
    "noto sans cjk jp",
    "ＭＳ ゴシック",
    "ＭＳ Ｐゴシック",
    "ＭＳ 明朝",
    "ＭＳ Ｐ明朝",
    "ｍｓ ゴシック",
    "ｍｓ ｐゴシック",
    "ｍｓ 明朝",
    "ｍｓ ｐ明朝",
    "メイリオ",
    "游ゴシック",
    "游明朝",
    # Korean standard system fonts
    "malgun gothic",
    "gulim",
    "dotum",
    "batang",
    "맑은 고딕",
    "굴림",
    "돋움",
    "바탕",
    # Standard Latin system fonts referenced by RGSS defaults
    "arial",
    "tahoma",
    "verdana",
    "times new roman",
    "courier new",
    "helvetica",
    "sans-serif",
    "serif",
    "monospace",
)


def _cpp_utf8_literal(text: str) -> str:
    encoded = text.encode("utf-8")
    parts = []
    for byte in encoded:
        if 0x20 <= byte <= 0x7E and byte not in (ord('"'), ord("\\")):
            parts.append(chr(byte))
        else:
            parts.append(f"\\x{byte:02x}")
    return '"' + "".join(parts) + '"'


def _replacement() -> str:
    entries = "\n".join(f"\t\t{_cpp_utf8_literal(name)}," for name in FALLBACK_FAMILIES)
    return (
        "#ifdef MKXPZ_CJK_FONT\n"
        "static bool bundledCjkFallbackCovers(const char *name)\n"
        "{\n"
        "\tstd::string family(name);\n"
        "\tstd::transform(family.begin(), family.end(), family.begin(),\n"
        "\t\t[](unsigned char c){ return std::tolower(c); });\n"
        "\tstatic const char *const kFamilies[] = {\n"
        f"{entries}\n"
        "\t};\n"
        "\tfor (const char *candidate : kFamilies)\n"
        "\t{\n"
        "\t\tif (family == candidate)\n"
        "\t\t\treturn true;\n"
        "\t}\n"
        "\treturn false;\n"
        "}\n"
        "#endif\n"
        "\n"
        "bool Font::doesExist(const char *name)\n"
        "{\n"
        "\tif (!name)\n"
        "\t\treturn false;\n"
        "\n"
        "\tif (shState->fontState().fontPresent(name))\n"
        "\t\treturn true;\n"
        "#ifdef MKXPZ_CJK_FONT\n"
        "\treturn bundledCjkFallbackCovers(name);\n"
        "#else\n"
        "\treturn false;\n"
        "#endif\n"
        "}\n"
    )


def patch_font(source: str) -> str:
    replacement = _replacement()
    if source.count(ANCHOR) != 1 or "bundledCjkFallbackCovers" in source:
        raise ValueError("MKXP_CJK_FONT_SOURCE_INVALID")
    source = source.replace(ANCHOR, replacement, 1)

    include_anchor = "#include <unordered_map>\n"
    include_replacement = (
        "#include <unordered_map>\n"
        "#include <cstdio>\n"
        "#include <cstdlib>\n"
        "#include <vector>\n"
    )
    private_ctor_anchor = (
        "\tSharedFontStatePrivate()\n"
        "\t{\n"
        "\t\tMKXPZ_FORCED_ASSERT(!FT_Init_FreeType(&library));\n"
        "\t}\n"
        "\n"
        "\t~SharedFontStatePrivate()\n"
        "\t{\n"
        "\t\tppem_to_font.clear();\n"
        "\t\tFT_Done_FreeType(library);\n"
        "\t}\n"
    )
    private_ctor_replacement = (
        "\tbool extFallbackLoaded = false;\n"
        "\tstd::vector<uint8_t> extFallbackData;\n"
        "\n"
        "\tbool ensureExtFallbackLoaded() noexcept\n"
        "\t{\n"
        "\t\tif (extFallbackLoaded)\n"
        "\t\t\treturn !extFallbackData.empty();\n"
        "\t\textFallbackLoaded = true;\n"
        "\t\tconst char *path = std::getenv(\"RETROM_FALLBACK_FONT_PATH\");\n"
        "\t\tif (!path || path[0] == '\\0')\n"
        "\t\t\treturn false;\n"
        "\t\tstd::FILE *fp = std::fopen(path, \"rb\");\n"
        "\t\tif (!fp)\n"
        "\t\t\treturn false;\n"
        "\t\tstatic const size_t kMaxExtFontBytes = 64u * 1024u * 1024u;\n"
        "\t\tstd::vector<uint8_t> bytes;\n"
        "\t\tuint8_t chunk[65536];\n"
        "\t\tfor (;;)\n"
        "\t\t{\n"
        "\t\t\tconst size_t n = std::fread(chunk, 1, sizeof(chunk), fp);\n"
        "\t\t\tif (n > 0)\n"
        "\t\t\t{\n"
        "\t\t\t\tif (bytes.size() + n > kMaxExtFontBytes)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tstd::fclose(fp);\n"
        "\t\t\t\t\treturn false;\n"
        "\t\t\t\t}\n"
        "\t\t\t\tbytes.insert(bytes.end(), chunk, chunk + n);\n"
        "\t\t\t}\n"
        "\t\t\tif (n < sizeof(chunk))\n"
        "\t\t\t{\n"
        "\t\t\t\tif (std::ferror(fp))\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tstd::fclose(fp);\n"
        "\t\t\t\t\treturn false;\n"
        "\t\t\t\t}\n"
        "\t\t\t\tbreak;\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t\tstd::fclose(fp);\n"
        "\t\tif (bytes.size() < 12)\n"
        "\t\t\treturn false;\n"
        "\t\textFallbackData = std::move(bytes);\n"
        "\t\treturn true;\n"
        "\t}\n"
        "\n"
        "\tSharedFontStatePrivate()\n"
        "\t{\n"
        "\t\tMKXPZ_FORCED_ASSERT(!FT_Init_FreeType(&library));\n"
        "\t}\n"
        "\n"
        "\t~SharedFontStatePrivate()\n"
        "\t{\n"
        "\t\tppem_to_font.clear();\n"
        "\t\tFT_Done_FreeType(library);\n"
        "\t\textFallbackData.clear();\n"
        "\t}\n"
    )
    get_font_anchor = (
        "\tif (family.empty())\n"
        "\t\tfamily = p->defaultFamily;\n"
        "\n"
        "\t/* Check for substitutions */\n"
        "\tif (p->subs.contains(family))\n"
        "\t\tfamily = p->subs[family];\n"
        "\n"
        "\t/* Find out if the font asset exists */\n"
        "\tconst FontSet &req = p->sets[family];\n"
        "\n"
        "\tif (req->empty())\n"
        "\t{\n"
        "\t\t/* Doesn't exist; use built-in font */\n"
        "\t\tfamily = \"\";\n"
        "\t}\n"
    )
    get_font_replacement = (
        "\tif (family == \"\\x02\")\n"
        "\t{\n"
        "#ifdef MKXPZ_RETRO\n"
        "\t\tif (!p->ensureExtFallbackLoaded())\n"
        "\t\t\treturn nullptr;\n"
        "#else\n"
        "\t\treturn nullptr;\n"
        "#endif\n"
        "\t}\n"
        "\telse if (family == \"\\x01\")\n"
        "\t{\n"
        "\t\tfamily = \"\";\n"
        "\t}\n"
        "\telse\n"
        "\t{\n"
        "\t\tif (family.empty())\n"
        "\t\t\tfamily = p->defaultFamily;\n"
        "\n"
        "\t\t/* Check for substitutions */\n"
        "\t\tif (p->subs.contains(family))\n"
        "\t\t\tfamily = p->subs[family];\n"
        "\t}\n"
        "\n"
        "\t/* Find out if the font asset exists */\n"
        "\tconst FontSet &req = p->sets[family];\n"
        "\n"
        "\tif (family != \"\\x02\" && (family.empty() || req->empty()))\n"
        "\t{\n"
        "\t\t/* Doesn't exist; use built-in font */\n"
        "\t\tfamily = \"\";\n"
        "\t}\n"
    )
    open_face_anchor = (
        "#ifdef MKXPZ_RETRO\n"
        "\tboost::optional<SharedFontStatePrivate::PoolEntry> entry;\n"
        "\tif (family.empty())\n"
        "\t{\n"
        "\t\tentry = SharedFontStatePrivate::PoolEntry();\n"
        "\t\tif (FT_New_Memory_Face(p->library, BNDL_F_D(BUNDLED_FONT), BNDL_F_L(BUNDLED_FONT), 0, &entry->font))\n"
        "\t\t{\n"
        "\t\t\tentry->font = nullptr;\n"
        "\t\t\tp->size_to_ppem.remove(key);\n"
        "\t\t\texception = Exception(Exception::SDLError, \"failed to load font\");\n"
        "\t\t\treturn nullptr;\n"
        "\t\t}\n"
        "\t}\n"
    )
    open_face_replacement = (
        "#ifdef MKXPZ_RETRO\n"
        "\tboost::optional<SharedFontStatePrivate::PoolEntry> entry;\n"
        "\tif (family == \"\\x02\")\n"
        "\t{\n"
        "\t\tentry = SharedFontStatePrivate::PoolEntry();\n"
        "\t\tif (FT_New_Memory_Face(p->library, p->extFallbackData.data(), (FT_Long)p->extFallbackData.size(), 0, &entry->font))\n"
        "\t\t{\n"
        "\t\t\tentry->font = nullptr;\n"
        "\t\t\tp->extFallbackData.clear();\n"
        "\t\t\tp->size_to_ppem.remove(key);\n"
        "\t\t\texception = Exception(Exception::SDLError, \"failed to load external fallback font\");\n"
        "\t\t\treturn nullptr;\n"
        "\t\t}\n"
        "\t\tif (!FT_IS_SCALABLE(entry->font) || !FT_Get_Sfnt_Table(entry->font, FT_SFNT_OS2) || !FT_Get_Sfnt_Table(entry->font, FT_SFNT_HHEA))\n"
        "\t\t{\n"
        "\t\t\tentry.reset();\n"
        "\t\t\tp->extFallbackData.clear();\n"
        "\t\t\tp->size_to_ppem.remove(key);\n"
        "\t\t\texception = Exception(Exception::SDLError, \"unsupported external fallback font\");\n"
        "\t\t\treturn nullptr;\n"
        "\t\t}\n"
        "\t}\n"
        "\telse if (family.empty())\n"
        "\t{\n"
        "\t\tentry = SharedFontStatePrivate::PoolEntry();\n"
        "\t\tif (FT_New_Memory_Face(p->library, BNDL_F_D(BUNDLED_FONT), BNDL_F_L(BUNDLED_FONT), 0, &entry->font))\n"
        "\t\t{\n"
        "\t\t\tentry->font = nullptr;\n"
        "\t\t\tp->size_to_ppem.remove(key);\n"
        "\t\t\texception = Exception(Exception::SDLError, \"failed to load font\");\n"
        "\t\t\treturn nullptr;\n"
        "\t\t}\n"
        "\t}\n"
    )
    library_anchor = (
        "#ifdef MKXPZ_RETRO\n"
        "FT_Library SharedFontState::getLibrary() const noexcept\n"
        "{\n"
        "\treturn p->library;\n"
        "}\n"
    )
    library_replacement = (
        "#ifdef MKXPZ_RETRO\n"
        "FT_Face SharedFontState::getBundledFont(int size, float hiresMult)\n"
        "{\n"
        "#ifdef MKXPZ_CJK_FONT\n"
        "\tException unused;\n"
        "\tFT_Face face = getFont(unused, \"\\x01\", size, hiresMult, 0);\n"
        "\treturn unused.is_error() ? nullptr : face;\n"
        "#else\n"
        "\t(void)size;\n"
        "\t(void)hiresMult;\n"
        "\treturn nullptr;\n"
        "#endif\n"
        "}\n"
        "\n"
        "FT_Face SharedFontState::getExternalFallbackFont(int size, float hiresMult)\n"
        "{\n"
        "\tException unused;\n"
        "\tFT_Face face = getFont(unused, \"\\x02\", size, hiresMult, 0);\n"
        "\treturn unused.is_error() ? nullptr : face;\n"
        "}\n"
        "\n"
        "FT_Library SharedFontState::getLibrary() const noexcept\n"
        "{\n"
        "\treturn p->library;\n"
        "}\n"
    )
    font_sdl_anchor = (
        "\treturn *font;\n"
        "}\n"
        "\n"
        "#ifdef MKXPZ_RETRO\n"
        "#ifndef MKXPZ_SANDBOX_SERIAL_FONT_H\n"
    )
    font_sdl_replacement = (
        "\treturn *font;\n"
        "}\n"
        "\n"
        "#ifdef MKXPZ_RETRO\n"
        "FT_Face Font::getFallbackSdlFont()\n"
        "{\n"
        "\treturn shState->fontState().getBundledFont(p->size, p->hiresMult);\n"
        "}\n"
        "\n"
        "FT_Face Font::getExternalFallbackSdlFont()\n"
        "{\n"
        "\treturn shState->fontState().getExternalFallbackFont(p->size, p->hiresMult);\n"
        "}\n"
        "#endif // MKXPZ_RETRO\n"
        "\n"
        "#ifdef MKXPZ_RETRO\n"
        "#ifndef MKXPZ_SANDBOX_SERIAL_FONT_H\n"
    )
    for anchor, repl in (
        (include_anchor, include_replacement),
        (private_ctor_anchor, private_ctor_replacement),
        (get_font_anchor, get_font_replacement),
        (open_face_anchor, open_face_replacement),
        (library_anchor, library_replacement),
        (font_sdl_anchor, font_sdl_replacement),
    ):
        if source.count(anchor) != 1:
            raise ValueError("MKXP_CJK_FONT_SOURCE_INVALID")
        source = source.replace(anchor, repl, 1)
    return source


def patch_font_header(source: str) -> str:
    sfs_anchor = (
        "#ifdef MKXPZ_RETRO\n"
        "\tFT_Library getLibrary() const noexcept;\n"
        "#endif // MKXPZ_RETRO\n"
    )
    sfs_replacement = (
        "#ifdef MKXPZ_RETRO\n"
        "\tFT_Face getBundledFont(int size, float hiresMult);\n"
        "\tFT_Face getExternalFallbackFont(int size, float hiresMult);\n"
        "\tFT_Library getLibrary() const noexcept;\n"
        "#endif // MKXPZ_RETRO\n"
    )
    font_anchor = "\tgetSdlFont(Exception &exception, int outline_size);\n"
    font_replacement = (
        "\tgetSdlFont(Exception &exception, int outline_size);\n"
        "#ifdef MKXPZ_RETRO\n"
        "\tFT_Face getFallbackSdlFont();\n"
        "\tFT_Face getExternalFallbackSdlFont();\n"
        "#endif // MKXPZ_RETRO\n"
    )
    if "getBundledFont" in source or source.count(sfs_anchor) != 1 or source.count(font_anchor) != 1:
        raise ValueError("MKXP_CJK_FONT_HEADER_INVALID")
    return source.replace(sfs_anchor, sfs_replacement, 1).replace(font_anchor, font_replacement, 1)


def patch_bitmap_header(source: str) -> str:
    anchor = "\tSDL_Surface *drawTextInner(FT_Face font, const char *str, SDL_Color &c, size_t outline);\n"
    replacement = "\tSDL_Surface *drawTextInner(FT_Face font, FT_Face fallback, FT_Face extFallback, const char *str, SDL_Color &c, size_t outline);\n"
    if source.count(anchor) != 1:
        raise ValueError("MKXP_CJK_BITMAP_HEADER_INVALID")
    return source.replace(anchor, replacement, 1)


def patch_bitmap(source: str) -> str:
    if "resolveGlyphFont" in source:
        raise ValueError("MKXP_CJK_BITMAP_SOURCE_INVALID")
    replacements = (
        (
            "static std::pair<IntRect, size_t> textRect(FT_Face font, const char *str, bool solid, bool bold, bool italic, int max_width = INT_MAX)\n"
            "{\n"
            "    const unsigned short bold_width = bold ? GET_BOLD_WIDTH(font) : 0;\n"
            "    const unsigned short italic_width = italic ? GET_ITALIC_WIDTH(font) : 0;",
            'extern "C" bool retrom_text_hook_font_priority(void) noexcept;\n'
            "\n"
            "static inline bool isCjkPriorityCodepoint(uint32_t charcode) noexcept\n"
            "{\n"
            "    return (charcode >= 0x3400 && charcode <= 0x4DBF)\n"
            "        || (charcode >= 0x4E00 && charcode <= 0x9FFF)\n"
            "        || (charcode >= 0xF900 && charcode <= 0xFAFF)\n"
            "        || (charcode >= 0x20000 && charcode <= 0x323AF)\n"
            "        || (charcode >= 0x2E80 && charcode <= 0x2FDF)\n"
            "        || (charcode >= 0x3000 && charcode <= 0x303F)\n"
            "        || (charcode >= 0xFF00 && charcode <= 0xFFEF)\n"
            "        || charcode == 0x2014 || charcode == 0x2015\n"
            "        || charcode == 0x2018 || charcode == 0x2019\n"
            "        || charcode == 0x201C || charcode == 0x201D\n"
            "        || charcode == 0x2026;\n"
            "}\n"
            "\n"
            "static inline FT_Face resolveGlyphFont(FT_Face primary, FT_Face fallback, FT_Face extFallback, uint32_t charcode)\n"
            "{\n"
            "    if (retrom_text_hook_font_priority() && isCjkPriorityCodepoint(charcode))\n"
            "    {\n"
            "        if (extFallback && FT_Get_Char_Index(extFallback, charcode) != 0)\n"
            "            return extFallback;\n"
            "        if (fallback && FT_Get_Char_Index(fallback, charcode) != 0)\n"
            "            return fallback;\n"
            "    }\n"
            "    if (FT_Get_Char_Index(primary, charcode) != 0)\n"
            "        return primary;\n"
            "    if (extFallback && extFallback != primary && FT_Get_Char_Index(extFallback, charcode) != 0)\n"
            "        return extFallback;\n"
            "    if (fallback && fallback != primary && FT_Get_Char_Index(fallback, charcode) != 0)\n"
            "        return fallback;\n"
            "    return primary;\n"
            "}\n"
            "\n"
            "static std::pair<IntRect, size_t> textRect(FT_Face font, FT_Face fallback, FT_Face extFallback, const char *str, bool solid, bool bold, bool italic, int max_width = INT_MAX)\n"
            "{\n"
            "    const unsigned short bold_width = bold ? GET_BOLD_WIDTH(font) : 0;",
        ),
        (
            "            if (FT_Load_Char(font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_BITMAP_METRICS_ONLY | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_BITMAP_METRICS_ONLY | FT_LOAD_TARGET_NORMAL)))\n"
            "                continue;\n"
            "\n"
            "            int glyph_left = glyph_x + font->glyph->bitmap_left;\n"
            "            int glyph_right = glyph_left + font->glyph->bitmap.width + bold_width + italic_width;\n"
            "            int glyph_top = glyph_y - font->glyph->bitmap_top;\n"
            "            int glyph_bottom = glyph_top + font->glyph->bitmap.rows;\n"
            "\n"
            "            glyph_x += font->glyph->advance.x / 64 + bold_width;\n"
            "            glyph_y += font->glyph->advance.y / 64;",
            "            FT_Face active_font = resolveGlyphFont(font, fallback, extFallback, charcode);\n"
            "            const unsigned short italic_width = italic ? GET_ITALIC_WIDTH(active_font) : 0;\n"
            "            if (FT_Load_Char(active_font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_BITMAP_METRICS_ONLY | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_BITMAP_METRICS_ONLY | FT_LOAD_TARGET_NORMAL)))\n"
            "                continue;\n"
            "\n"
            "            int glyph_left = glyph_x + active_font->glyph->bitmap_left;\n"
            "            int glyph_right = glyph_left + active_font->glyph->bitmap.width + bold_width + italic_width;\n"
            "            int glyph_top = glyph_y - active_font->glyph->bitmap_top;\n"
            "            int glyph_bottom = glyph_top + active_font->glyph->bitmap.rows;\n"
            "\n"
            "            glyph_x += active_font->glyph->advance.x / 64 + bold_width;\n"
            "            glyph_y += active_font->glyph->advance.y / 64;",
        ),
        (
            "SDL_Surface *Bitmap::drawTextInner(FT_Face font, const char *str, SDL_Color &c, size_t outline)\n"
            "{\n"
            "    const bool solid = p->font->isSolid();\n"
            "    const bool bold = p->font->getBold();\n"
            "    const unsigned short bold_width = bold ? GET_BOLD_WIDTH(font) : 0;\n"
            "    const bool italic = p->font->getItalic();\n"
            "    const bool needs_transform = italic || outline > 0;\n"
            "    IntRect bitmapRect = textRect(font, str, solid, bold, italic).first;",
            "SDL_Surface *Bitmap::drawTextInner(FT_Face font, FT_Face fallback, FT_Face extFallback, const char *str, SDL_Color &c, size_t outline)\n"
            "{\n"
            "    const bool solid = p->font->isSolid();\n"
            "    const bool bold = p->font->getBold();\n"
            "    const unsigned short bold_width = bold ? GET_BOLD_WIDTH(font) : 0;\n"
            "    const bool italic = p->font->getItalic();\n"
            "    const bool needs_transform = italic || outline > 0;\n"
            "    IntRect bitmapRect = textRect(font, fallback, extFallback, str, solid, bold, italic).first;",
        ),
        (
            "            if (needs_transform)\n"
            "            {\n"
            "                if (FT_Load_Char(font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_TARGET_NORMAL)))\n"
            "                    continue;\n"
            "                if (italic)\n"
            "                    FT_Outline_Transform(&font->glyph->outline, &ITALIC_TRANSFORM);\n"
            "                if (FT_Get_Glyph(font->glyph, &glyph))\n"
            "                    continue;",
            "            FT_Face active_font = resolveGlyphFont(font, fallback, extFallback, charcode);\n"
            "            if (needs_transform)\n"
            "            {\n"
            "                if (FT_Load_Char(active_font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_TARGET_NORMAL)))\n"
            "                    continue;\n"
            "                if (italic)\n"
            "                    FT_Outline_Transform(&active_font->glyph->outline, &ITALIC_TRANSFORM);\n"
            "                if (FT_Get_Glyph(active_font->glyph, &glyph))\n"
            "                    continue;",
        ),
        (
            "            else\n"
            "            {\n"
            "                if (FT_Load_Char(font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_RENDER | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_RENDER | FT_LOAD_TARGET_NORMAL)))\n"
            "                    continue;\n"
            "            }\n"
            "\n"
            "            int glyph_left = std::max(0, glyph_x + (needs_transform ? ((FT_BitmapGlyph)glyph)->left : font->glyph->bitmap_left));\n"
            "            int glyph_top = std::max(0, glyph_y - (needs_transform ? ((FT_BitmapGlyph)glyph)->top : font->glyph->bitmap_top));\n"
            "            FT_Bitmap *bitmap = needs_transform ? &((FT_BitmapGlyph)glyph)->bitmap : &font->glyph->bitmap;",
            "            else\n"
            "            {\n"
            "                if (FT_Load_Char(active_font, charcode, solid ? (FT_LOAD_DEFAULT | FT_LOAD_RENDER | FT_LOAD_TARGET_MONO) : (FT_LOAD_DEFAULT | FT_LOAD_RENDER | FT_LOAD_TARGET_NORMAL)))\n"
            "                    continue;\n"
            "            }\n"
            "\n"
            "            int glyph_left = std::max(0, glyph_x + (needs_transform ? ((FT_BitmapGlyph)glyph)->left : active_font->glyph->bitmap_left));\n"
            "            int glyph_top = std::max(0, glyph_y - (needs_transform ? ((FT_BitmapGlyph)glyph)->top : active_font->glyph->bitmap_top));\n"
            "            FT_Bitmap *bitmap = needs_transform ? &((FT_BitmapGlyph)glyph)->bitmap : &active_font->glyph->bitmap;",
        ),
        (
            "            glyph_x += font->glyph->advance.x / 64 + bold_width;\n"
            "            glyph_y += font->glyph->advance.y / 64;",
            "            glyph_x += active_font->glyph->advance.x / 64 + bold_width;\n"
            "            glyph_y += active_font->glyph->advance.y / 64;",
        ),
        (
            "#ifdef MKXPZ_RETRO\n"
            "    size_t charLimit = textRect(sdlFont, str, false, false, false, std::min(width() - rect.x, rect.w) / squeezeLimit).second;\n"
            "#else",
            "#ifdef MKXPZ_RETRO\n"
            "    FT_Face fallbackFont = p->font->getFallbackSdlFont();\n"
            "    FT_Face extFallbackFont = p->font->getExternalFallbackSdlFont();\n"
            "    size_t charLimit = textRect(sdlFont, fallbackFont, extFallbackFont, str, false, false, false, std::min(width() - rect.x, rect.w) / squeezeLimit).second;\n"
            "#else",
        ),
        (
            "#ifdef MKXPZ_RETRO\n"
            "    txtSurf = drawTextInner(sdlFont, str, c, 0);\n"
            "#else",
            "#ifdef MKXPZ_RETRO\n"
            "    txtSurf = drawTextInner(sdlFont, fallbackFont, extFallbackFont, str, c, 0);\n"
            "#else",
        ),
        (
            "#ifdef MKXPZ_RETRO\n"
            "        outline = drawTextInner(sdlOutline, str, co, scaledOutlineSize);\n"
            "#else",
            "#ifdef MKXPZ_RETRO\n"
            "        outline = drawTextInner(sdlOutline, fallbackFont, extFallbackFont, str, co, scaledOutlineSize);\n"
            "#else",
        ),
        (
            "    const IntRect rect = textRect(font, fixupString(str).c_str(), p->font->isSolid(), bold, italic).first;",
            "    FT_Face fallbackFont = p->font->getFallbackSdlFont();\n"
            "    FT_Face extFallbackFont = p->font->getExternalFallbackSdlFont();\n"
            "    const IntRect rect = textRect(font, fallbackFont, extFallbackFont, fixupString(str).c_str(), p->font->isSolid(), bold, italic).first;",
        ),
    )
    for anchor, repl in replacements:
        if source.count(anchor) != 1:
            raise ValueError("MKXP_CJK_BITMAP_SOURCE_INVALID")
        source = source.replace(anchor, repl, 1)
    return source


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    root = parser.parse_args().source
    font_h = root / "mkxp-z/src/display/font.h"
    font_cpp = root / "mkxp-z/src/display/font.cpp"
    bitmap_h = root / "mkxp-z/src/display/bitmap.h"
    bitmap_cpp = root / "mkxp-z/src/display/bitmap.cpp"
    font_h.write_text(patch_font_header(font_h.read_text(encoding="utf-8")), encoding="utf-8")
    font_cpp.write_text(patch_font(font_cpp.read_text(encoding="utf-8")), encoding="utf-8")
    bitmap_h.write_text(patch_bitmap_header(bitmap_h.read_text(encoding="utf-8")), encoding="utf-8")
    bitmap_cpp.write_text(patch_bitmap(bitmap_cpp.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

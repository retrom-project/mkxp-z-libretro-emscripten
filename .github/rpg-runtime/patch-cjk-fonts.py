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
    return source.replace(ANCHOR, replacement, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    root = parser.parse_args().source
    font = root / "mkxp-z/src/display/font.cpp"
    font.write_text(patch_font(font.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

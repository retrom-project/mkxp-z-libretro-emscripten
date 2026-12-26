"""Regressions for mkxp-z RTXTTHK1 C++ dictionary, patcher, RGSS1/2/3 Ruby hooks, and CJK priority."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest


RECIPE = Path(__file__).resolve().parent
ROOT = RECIPE.parents[1]


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, RECIPE / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def encode_rthk(
    speakers: dict[str, str] | None = None,
    by_id: dict[str, str] | None = None,
    by_text: dict[str, str] | None = None,
    *,
    version: int = 1,
    font_priority: bool = True,
) -> bytes:
    out = bytearray()
    out.extend(b"RTXTTHK1")
    out.extend(struct.pack("<II", version, 1 if font_priority else 0))
    for section in (speakers or {}, by_id or {}, by_text or {}):
        items = sorted(section.items(), key=lambda pair: pair[0])
        out.extend(struct.pack("<I", len(items)))
        for k, v in items:
            kb = k.encode("utf-8")
            vb = v.encode("utf-8")
            out.extend(struct.pack("<I", len(kb)))
            out.extend(kb)
            out.extend(struct.pack("<I", len(vb)))
            out.extend(vb)
    return bytes(out)


class MkxpTextHookTests(unittest.TestCase):
    def test_patcher_applies_cleanly_fails_closed_and_composes_with_build_core_pipeline(self):
        text_hook = load_module("patch_text_hook", "patch-text-hook.py")
        ruby_compat = load_module("patch_ruby_compat", "patch-ruby-compat.py")
        game_editor = load_module("patch_game_editor", "patch-game-editor.py")
        startup = load_module("patch_startup", "patch-startup.py")
        cjk_fonts = load_module("patch_cjk_fonts", "patch-cjk-fonts.py")

        script_bytes = (RECIPE / "text-hook.rb").read_bytes()
        cases = (
            ("mkxp-z/src/meson.build", text_hook.patch_src_meson),
            ("mkxp-z/src/core.cpp", text_hook.patch_core_cpp),
            (
                "mkxp-z/binding-sandbox/binding-sandbox.cpp",
                lambda src: text_hook.patch_binding_sandbox_cpp(src, script_bytes),
            ),
        )
        for relative, fn in cases:
            with self.subTest(file=relative):
                pristine = (ROOT / relative).read_text(encoding="utf-8")
                patched = fn(pristine)
                self.assertNotEqual(patched, pristine)
                with self.assertRaisesRegex(ValueError, "MKXP_TEXT_HOOK_SOURCE_INVALID"):
                    fn(patched)
                with self.assertRaisesRegex(ValueError, "MKXP_TEXT_HOOK_SOURCE_INVALID"):
                    fn("// drifted source\n")

        # Compose full build_core() patch sequence in exact build-web.sh order.
        core_src = (ROOT / "mkxp-z/src/core.cpp").read_text(encoding="utf-8")
        core_src = startup.patch_core(core_src)
        core_src = game_editor.patch_core_cpp(core_src)
        core_src = text_hook.patch_core_cpp(core_src)
        self.assertIn("retrom_text_hook::init_from_env();", core_src)
        self.assertIn("retrom_text_hook::reset();", core_src)

        binding_src = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text(encoding="utf-8")
        binding_src = ruby_compat.patch_binding(binding_src)
        binding_src = text_hook.patch_binding_sandbox_cpp(binding_src, script_bytes)
        self.assertIn('rb_define_module, "RetromTextHook"', binding_src)
        self.assertNotIn('rb_define_module, "MKXP"', binding_src)
        for method_name in ("active?", "font_priority?", "rgss_version", "translate", "translate_speaker", "translate_id"):
            self.assertIn(f'"{method_name}"', binding_src)
        self.assertIn("rb_enc_get_index", binding_src)
        self.assertIn("rb_ascii8bit_encindex", binding_src)
        self.assertIn("rb_utf8_encindex", binding_src)
        self.assertIn("rb_enc_associate_index", binding_src)
        self.assertIn("mkxp_str_new", binding_src)
        # Ensure text-hook.rb eval is wrapped with syntax-transform disable/reset before script execution loop
        eval_section = binding_src.split("if (retrom_text_hook::is_active()) {", 1)[1].split("while (true) {", 1)[0]
        self.assertLess(eval_section.index("disable_syntax_transform_for_next_eval"), eval_section.index("mkxp_text_hook_ruby_bytes"))
        self.assertLess(eval_section.index("mkxp_text_hook_ruby_bytes"), eval_section.index("reset_syntax_transform_for_next_eval"))

        # Ensure patch-cjk-fonts.py composes cleanly with patch-startup.py and wires extFallback + font_priority
        font_src = (ROOT / "mkxp-z/src/display/font.cpp").read_text(encoding="utf-8")
        font_patched = cjk_fonts.patch_font(startup.patch_font_scan(startup.patch_font(font_src)))
        self.assertIn('std::getenv("RETROM_FALLBACK_FONT_PATH")', font_patched)
        self.assertIn("SharedFontState::getExternalFallbackFont", font_patched)
        bitmap_src = (ROOT / "mkxp-z/src/display/bitmap.cpp").read_text(encoding="utf-8")
        bitmap_patched = cjk_fonts.patch_bitmap(bitmap_src)
        self.assertIn("retrom_text_hook_font_priority", bitmap_patched)
        self.assertIn("isCjkPriorityCodepoint", bitmap_patched)
        self.assertIn("getExternalFallbackSdlFont", bitmap_patched)

        # Ensure build-web.sh wires patch-text-hook.py in build_core()
        build_web = (RECIPE / "build-web.sh").read_text(encoding="utf-8")
        core_phase = build_web.split("build_core() {\n", 1)[1].split("\nbuild_frontend() {\n", 1)[0]
        self.assertIn("patch-text-hook.py", core_phase)

    def test_cpp_rtxtthk1_parser_lookup_idempotency_and_bounds(self):
        valid_rthk = encode_rthk(
            speakers={
                "アリス": "爱丽丝",
                "勇者": "勇者大人",
            },
            by_id={
                "Data/Map001.rvdata2\0ev1:p0:0": "地图一专属台词",
                "dirA/Map002.rvdata2\0ev1:p0:0": "目录A台词",
                "dirB/Map002.rvdata2\0ev1:p0:0": "目录B台词",
                "dictionary.json\01": "不应命中的JSON",
                "Map001.JSON\0ev1:p0:0": "不应命中的大写JSON",
                "1": "不应命中的裸ID",
            },
            by_text={
                "こんにちは": "你好",
                "赤い文字": "红字",
                "第1行": "第一行",
                "\\C[1]赤い文字\\C[0]": "\\C[1]整行红字\\C[0]",
                "行A\n行B": "译A\n译B",
                "译A": "绝不能二次翻译的译A",
                "セリフ本体": "台词正文",
                "チェーン1": "チェーン2",
                "チェーン2": "チェーン3",
                "%2に%1を装備した": "为%2装备了%1",
                "HP回復50% (Potion+1)": "HP恢复50% (Potion+1) / Quest目标",
                "特殊漢字テスト": "门广复骨直鬱齉龍𠮷々〇ヶ「『【】』」……——",
                "CRLF行1\r\nCRLF行2": "换行1\n换行2",
            },
            font_priority=True,
        )
        no_priority_rthk = encode_rthk(
            by_text={"こんにちは": "你好"},
            font_priority=False,
        )
        empty_rthk = encode_rthk(font_priority=True)

        harness = r'''
#include "retrom-text-hook.h"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

static std::vector<uint8_t> read_bin(const char *path) {
    std::ifstream ifs(path, std::ios::binary);
    return std::vector<uint8_t>((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
}

int main(int argc, char **argv) {
    assert(argc == 4);
    const char *valid_path = argv[1];
    const char *noprio_path = argv[2];
    const char *empty_path = argv[3];

    // 1. Inactive before load
    retrom_text_hook::reset();
    assert(!retrom_text_hook::is_active());
    assert(!retrom_text_hook::font_priority());
    assert(!retrom_text_hook_font_priority());

    // 2. Load via RETROM_TEXT_HOOK_PATH env var
    setenv("RETROM_TEXT_HOOK_PATH", valid_path, 1);
    retrom_text_hook::init_from_env();
    assert(retrom_text_hook::is_active());
    assert(retrom_text_hook::font_priority());
    assert(retrom_text_hook_font_priority());

    std::string out;
    // Exact match
    assert(retrom_text_hook::translate_text("こんにちは", out) && out == "你好");
    // Idempotency on translated value
    assert(!retrom_text_hook::translate_text("你好", out));
    // Chain idempotency: チェーン1 -> チェーン2, second pass stays チェーン2 (never チェーン3!)
    assert(retrom_text_hook::translate_text("チェーン1", out) && out == "チェーン2");
    assert(!retrom_text_hook::translate_text("チェーン2", out));

    // Whitespace-preserving trimmed match (ASCII + fullwidth U+3000)
    assert(retrom_text_hook::translate_text("  こんにちは\t", out) && out == "  你好\t");
    assert(retrom_text_hook::translate_text("\xE3\x80\x80こんにちは\xE3\x80\x80", out) && out == "\xE3\x80\x80你好\xE3\x80\x80");
    // Trimmed idempotency
    assert(!retrom_text_hook::translate_text("  你好  ", out));

    // Speaker 【...】 prefix + body (including escape-coded speaker)
    assert(retrom_text_hook::translate_text("【アリス】セリフ本体", out) && out == "【爱丽丝】台词正文");
    assert(retrom_text_hook::translate_text("【\\C[1]アリス\\C[0]】セリフ本体", out) && out == "【\\C[1]爱丽丝\\C[0]】台词正文");
    assert(retrom_text_hook::translate_text("□【アリス】こんにちは", out) && out == "□【爱丽丝】你好");
    assert(retrom_text_hook::translate_speaker("アリス", out) && out == "爱丽丝");
    assert(retrom_text_hook::translate_speaker("【アリス】", out) && out == "【爱丽丝】");
    assert(!retrom_text_hook::translate_speaker("爱丽丝", out));

    // Split line from multi-line translation must stay idempotent!
    assert(!retrom_text_hook::translate_text("译A", out));

    // Escape-code segmented fallback + Yanfly \n<speaker> + post-converted \x1B escapes
    assert(retrom_text_hook::translate_text("\\C[2]赤い文字\\C[0]", out) && out == "\\C[2]红字\\C[0]");
    assert(!retrom_text_hook::translate_text("\\C[2]红字\\C[0]", out));
    assert(retrom_text_hook::translate_text("\x1b" "C[2]赤い文字\x1b" "C[0]", out) && out == "\x1b" "C[2]红字\x1b" "C[0]");
    assert(retrom_text_hook::translate_text("\\n<アリス>こんにちは\\.", out) && out == "\\n<爱丽丝>你好\\.");

    // Multi-line: whole-line escape match vs cross-line escape match
    assert(retrom_text_hook::translate_text("第1行\n\\C[1]赤い文字\\C[0]", out) && out == "第一行\n\\C[1]整行红字\\C[0]");
    assert(retrom_text_hook::translate_text("\\C[1]行A\n行B\\C[0]", out) && out == "\\C[1]译A\n译B\\C[0]");
    assert(retrom_text_hook::translate_text("CRLF行1\nCRLF行2", out) && out == "换行1\n换行2");

    // Reordered placeholders, mixed CJK+ASCII, rare/SMP CJK
    assert(retrom_text_hook::translate_text("%2に%1を装備した", out) && out == "为%2装备了%1");
    assert(retrom_text_hook::translate_text("HP回復50% (Potion+1)", out) && out == "HP恢复50% (Potion+1) / Quest目标");
    assert(retrom_text_hook::translate_text("特殊漢字テスト", out) && out == "门广复骨直鬱齉龍𠮷々〇ヶ「『【】』」……——");

    // Scoped by_id: exact, backslash/case normalization, unambiguous basename, .json/bare rejection, ambiguous basename rejection
    assert(retrom_text_hook::translate_id("Data/Map001.rvdata2", "ev1:p0:0", "fallback", out) && out == "地图一专属台词");
    assert(retrom_text_hook::translate_id("./data\\MAP001.RVDATA2", "EV1:P0:0", "fallback", out) && out == "地图一专属台词");
    assert(retrom_text_hook::translate_id("Map001.rvdata2", "ev1:p0:0", "fallback", out) && out == "地图一专属台词");
    // .json file paths must NEVER match by_id (falls back to translate_text)
    assert(!retrom_text_hook::translate_id("dictionary.json", "1", "untouched", out));
    assert(!retrom_text_hook::translate_id("Map001.json", "ev1:p0:0", "untouched", out));
    // Bare integer IDs must NEVER match by_id
    assert(!retrom_text_hook::translate_id("", "1", "untouched", out));
    // Ambiguous basename rejected on bare basename, resolved on full path
    assert(!retrom_text_hook::translate_id("Map002.rvdata2", "ev1:p0:0", "untouched", out));
    assert(retrom_text_hook::translate_id("dirA/Map002.rvdata2", "ev1:p0:0", "untouched", out) && out == "目录A台词");
    assert(retrom_text_hook::translate_id("dirB/Map002.rvdata2", "ev1:p0:0", "untouched", out) && out == "目录B台词");

    // 3. font_priority = false
    assert(retrom_text_hook::load_from_file(noprio_path));
    assert(retrom_text_hook::is_active());
    assert(!retrom_text_hook::font_priority());
    assert(!retrom_text_hook_font_priority());

    // 4. Empty dictionary stays inactive and disables font_priority
    assert(!retrom_text_hook::load_from_file(empty_path));
    assert(!retrom_text_hook::is_active());
    assert(!retrom_text_hook::font_priority());

    // 5. Malformed payloads fail closed
    auto good = read_bin(valid_path);
    {
        auto bad_magic = good;
        bad_magic[0] = 'X';
        assert(!retrom_text_hook::load_from_bytes(bad_magic.data(), bad_magic.size()));
        assert(!retrom_text_hook::is_active());
    }
    {
        auto bad_ver = good;
        bad_ver[8] = 2;
        assert(!retrom_text_hook::load_from_bytes(bad_ver.data(), bad_ver.size()));
    }
    {
        auto trailing = good;
        trailing.push_back(0);
        assert(!retrom_text_hook::load_from_bytes(trailing.data(), trailing.size()));
    }
    {
        assert(!retrom_text_hook::load_from_bytes(good.data(), 20));
        assert(!retrom_text_hook::load_from_bytes(good.data(), good.size() - 1));
    }
    {
        // Forged huge entry count
        uint8_t forged[28];
        std::memcpy(forged, "RTXTTHK1", 8);
        uint32_t v = 1, f = 1, c = 1000000;
        std::memcpy(forged + 8, &v, 4);
        std::memcpy(forged + 12, &f, 4);
        std::memcpy(forged + 16, &c, 4);
        std::memset(forged + 20, 0, 8);
        assert(!retrom_text_hook::load_from_bytes(forged, sizeof(forged)));
    }
    {
        // Invalid UTF-8 byte in value
        uint8_t bad_utf8[38];
        std::memcpy(bad_utf8, "RTXTTHK1", 8);
        uint32_t v = 1, f = 0, z = 0, one = 1, kl = 1, vl = 2;
        std::memcpy(bad_utf8 + 8, &v, 4);
        std::memcpy(bad_utf8 + 12, &f, 4);
        std::memcpy(bad_utf8 + 16, &z, 4);
        std::memcpy(bad_utf8 + 20, &z, 4);
        std::memcpy(bad_utf8 + 24, &one, 4);
        std::memcpy(bad_utf8 + 28, &kl, 4);
        bad_utf8[32] = 'a';
        std::memcpy(bad_utf8 + 33, &vl, 4);
        bad_utf8[37] = 0xFF;
        assert(!retrom_text_hook::load_from_bytes(bad_utf8, sizeof(bad_utf8)));
    }

    // 6. Reset clears everything
    assert(retrom_text_hook::load_from_file(valid_path));
    assert(retrom_text_hook::is_active());
    retrom_text_hook::reset();
    assert(!retrom_text_hook::is_active());
    assert(!retrom_text_hook::font_priority());
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            valid_file = tmp / "valid.rthk"
            noprio_file = tmp / "noprio.rthk"
            empty_file = tmp / "empty.rthk"
            valid_file.write_bytes(valid_rthk)
            noprio_file.write_bytes(no_priority_rthk)
            empty_file.write_bytes(empty_rthk)
            harness_cpp = tmp / "test_rthk.cpp"
            harness_cpp.write_text(harness, encoding="utf-8")
            exe = tmp / "test_rthk"
            subprocess.run(
                [
                    "g++", "-std=c++14", "-fno-exceptions", "-fno-rtti",
                    "-Wall", "-Wextra", "-Werror",
                    "-I", str(RECIPE),
                    str(RECIPE / "retrom-text-hook.cpp"),
                    str(harness_cpp),
                    "-o", str(exe),
                ],
                check=True,
            )
            subprocess.run([str(exe), str(valid_file), str(noprio_file), str(empty_file)], check=True)

    def _build_fiddle_so(self, directory: Path) -> Path:
        bridge_cpp = directory / "bridge.cpp"
        bridge_cpp.write_text(
            r'''
#include "retrom-text-hook.h"
#include <cstring>
#include <string>

static std::string g_buf;

extern "C" {
int th_load_file(const char *path) {
    return retrom_text_hook::load_from_file(path) ? 1 : 0;
}
int th_active(void) {
    return retrom_text_hook::is_active() ? 1 : 0;
}
int th_font_priority(void) {
    return retrom_text_hook::font_priority() ? 1 : 0;
}
const char *th_translate(const char *ptr, size_t len, size_t *out_len) {
    g_buf.clear();
    if (!retrom_text_hook::translate_text(std::string(ptr, len), g_buf)) {
        *out_len = 0;
        return nullptr;
    }
    *out_len = g_buf.size();
    return g_buf.c_str();
}
const char *th_translate_speaker(const char *ptr, size_t len, size_t *out_len) {
    g_buf.clear();
    if (!retrom_text_hook::translate_speaker(std::string(ptr, len), g_buf)) {
        *out_len = 0;
        return nullptr;
    }
    *out_len = g_buf.size();
    return g_buf.c_str();
}
const char *th_translate_id(
    const char *f, size_t fl,
    const char *id, size_t idl,
    const char *fb, size_t fbl,
    size_t *out_len
) {
    g_buf.clear();
    if (!retrom_text_hook::translate_id(std::string(f, fl), std::string(id, idl), std::string(fb, fbl), g_buf)) {
        *out_len = 0;
        return nullptr;
    }
    *out_len = g_buf.size();
    return g_buf.c_str();
}
}
''',
            encoding="utf-8",
        )
        so_path = directory / "libretrom_th.so"
        subprocess.run(
            [
                "g++", "-std=c++14", "-fno-exceptions", "-fno-rtti",
                "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                "-I", str(RECIPE),
                str(RECIPE / "retrom-text-hook.cpp"),
                str(bridge_cpp),
                "-o", str(so_path),
            ],
            check=True,
        )
        return so_path

    def test_ruby_hooks_end_to_end_across_rgss1_rgss2_rgss3(self):
        rthk_bytes = encode_rthk(
            speakers={
                "ハロルド": "哈罗德",
                "テレーゼ": "特蕾莎",
                "アリス": "爱丽丝",
            },
            by_id={
                "Data/Map001.rvdata2\0ev1:p0:1": "专属映射行1\n专属映射行2",
            },
            by_text={
                # System / DB display fields
                "冒険の書": "冒险之书",
                "ゴールド": "金币",
                "炎": "火焰",
                "魔法": "法术",
                "剣": "长剑",
                "盾": "盾牌",
                "体力": "生命",
                "攻撃": "攻击",
                "勇者": "勇者大人",
                "伝説の英雄": "传说英雄",
                "火の玉": "火球术",
                "敵に火の玉を放つ": "向敌人释放火球",
                "は火の玉を唱えた！": "咏唱了火球术！",
                "激しい炎が燃え上がる！": "烈焰熊熊燃烧！",
                "ポーション": "回复药",
                "HPを50回復": "恢复50点HP",
                "鉄の剣": "铁剑",
                "頑丈な剣": "坚固的剑",
                "皮の盾": "皮盾",
                "軽い盾": "轻便的盾",
                "スライム": "史莱姆",
                "毒": "中毒",
                "は毒に侵された！": "中毒了！",
                "毒が治った！": "毒素消除了！",
                "始まりの村": "起始之村",
                "王都マップ": "王都地图",
                # Dangerous resource names & notes (MUST NOT be translated in asset/note/script/comment slots!)
                "Actor1": "绝不能替换的资源名Actor1",
                "Hero_Walk": "绝不能替换的行走图",
                "<boss_tag>": "绝不能替换的备注标签",
                "Battle1": "绝不能替换的BGM",
                "comment_text": "绝不能替换的注释",
                "script_call()": "绝不能替换的脚本",
                "switch_1": "绝不能替换的开关名",
                "event_meta": "绝不能替换的事件名",
                # Dialogue / Event commands
                "こんにちは": "你好",
                "XP行1\nXP行2": "XP译文1\nXP译文2\nXP译文3",
                "XP長文": "第1行\n第2行\n第3行\n第4行\n第5行",
                "VX行1\nVX行2": "VX译文1\nVX译文2",
                "スクロール1\nスクロール2": "滚动1\n滚动2",
                "はい": "是",
                "いいえ": "否",
                "新ニックネーム": "新称号",
                # Runtime UI / Dialogue
                "ニューゲーム": "新游戏",
                "コンティニュー": "继续游戏",
                "\\N[1]と\\P[2]の冒険": "\\N[1]与\\P[2]的冒险",
                "動的メッセージ": "动态台词",
                "選択肢A": "选项A",
                "あ": "绝不能替换的单字",
                "文字": "两字文本",
            },
            font_priority=True,
        )

        ruby_harness = r'''
require "fiddle"
require "fiddle/import"

so_path = ARGV[0]
rthk_path = ARGV[1]
hook_rb = ARGV[2]
rgss_ver = ARGV[3].to_i

lib = Fiddle.dlopen(so_path)
fn_load = Fiddle::Function.new(lib["th_load_file"], [Fiddle::TYPE_VOIDP], Fiddle::TYPE_INT)
fn_active = Fiddle::Function.new(lib["th_active"], [], Fiddle::TYPE_INT)
fn_prio = Fiddle::Function.new(lib["th_font_priority"], [], Fiddle::TYPE_INT)
fn_tr = Fiddle::Function.new(lib["th_translate"], [Fiddle::TYPE_VOIDP, Fiddle::TYPE_SIZE_T, Fiddle::TYPE_VOIDP], Fiddle::TYPE_VOIDP)
fn_sp = Fiddle::Function.new(lib["th_translate_speaker"], [Fiddle::TYPE_VOIDP, Fiddle::TYPE_SIZE_T, Fiddle::TYPE_VOIDP], Fiddle::TYPE_VOIDP)
fn_id = Fiddle::Function.new(
  lib["th_translate_id"],
  [Fiddle::TYPE_VOIDP, Fiddle::TYPE_SIZE_T, Fiddle::TYPE_VOIDP, Fiddle::TYPE_SIZE_T, Fiddle::TYPE_VOIDP, Fiddle::TYPE_SIZE_T, Fiddle::TYPE_VOIDP],
  Fiddle::TYPE_VOIDP
)

raise "load failed" unless fn_load.call(rthk_path) == 1

$__ver = rgss_ver
$__ruby18 = rgss_ver < 3

def mk_str(utf8)
  $__ruby18 ? utf8.b : utf8.dup.force_encoding(Encoding::UTF_8)
end

def assert_eq(actual, expected, label)
  if actual != expected
    raise "ASSERT FAILED [RGSS#{__ver_s}] #{label}: expected #{expected.inspect} (#{expected.respond_to?(:encoding) ? expected.encoding : '-'}), got #{actual.inspect} (#{actual.respond_to?(:encoding) ? actual.encoding : '-'})"
  end
  if actual.is_a?(String) && expected.is_a?(String) && actual.encoding != expected.encoding
    raise "ENCODING FAILED [RGSS#{__ver_s}] #{label}: expected #{expected.encoding}, got #{actual.encoding}"
  end
end

def __ver_s
  $__ver.to_s
end

# Simulate mkxp-z C++ RetromTextHook module with exact mkxp_str_new + encoding preservation semantics.
module ::RetromTextHook
  class << self
    def _wrap_out(ptr, len, orig)
      return orig if ptr.null?
      raw = ptr[0, len]
      if orig.is_a?(String) && (orig.encoding == Encoding::ASCII_8BIT || orig.encoding == Encoding::UTF_8)
        raw.force_encoding(orig.encoding)
      else
        raw.force_encoding($__ruby18 ? Encoding::ASCII_8BIT : Encoding::UTF_8)
      end
    end
  end
end

RetromTextHook.define_singleton_method(:active?) { fn_active.call != 0 }
RetromTextHook.define_singleton_method(:font_priority?) { fn_prio.call != 0 }
RetromTextHook.define_singleton_method(:rgss_version) { $__ver }
RetromTextHook.define_singleton_method(:translate) do |str|
  return str unless str.is_a?(String) && !str.empty? && fn_active.call != 0
  out_len = [0].pack("Q")
  ptr = fn_tr.call(str, str.bytesize, out_len)
  RetromTextHook._wrap_out(ptr, out_len.unpack1("Q"), str)
end
RetromTextHook.define_singleton_method(:translate_speaker) do |str|
  return str unless str.is_a?(String) && !str.empty? && fn_active.call != 0
  out_len = [0].pack("Q")
  ptr = fn_sp.call(str, str.bytesize, out_len)
  RetromTextHook._wrap_out(ptr, out_len.unpack1("Q"), str)
end
RetromTextHook.define_singleton_method(:translate_id) do |file, id, fb|
  return fb unless fn_active.call != 0
  f_s = file.is_a?(String) ? file : ""
  i_s = id.is_a?(String) ? id : ""
  fb_s = fb.is_a?(String) ? fb : ""
  out_len = [0].pack("Q")
  ptr = fn_id.call(f_s, f_s.bytesize, i_s, i_s.bytesize, fb_s, fb_s.bytesize, out_len)
  RetromTextHook._wrap_out(ptr, out_len.unpack1("Q"), fb)
end

# Simulate RGSS1/2 BasicObject hiding from patch-ruby-compat.py!
if $__ver < 3
  Object.send(:remove_const, :BasicObject) if Object.const_defined?(:BasicObject, false)
end

# Built-in C++ classes before game scripts run
$__fixtures = {}
module ::Kernel
  def load_data(filename, raw = false)
    return $__fixtures[filename][:raw] if raw
    $__fixtures[filename][:obj]
  end
  module_function :load_data
end

if $__ver >= 3
  module ::Kernel
    def rgss_main
      yield
    end
    module_function :rgss_main
  end
end

module ::Graphics
  @updates = 0
  def self.update; @updates += 1; end
  def self.transition(*); end
end

class ::Bitmap
  attr_reader :drawn, :measured
  def initialize
    @drawn = []
    @measured = []
  end
  def draw_text(*args)
    str = (args.length <= 3) ? args[1] : args[4]
    @drawn << str
  end
  def text_size(str)
    @measured << str
    str.bytesize
  end
end

module ::RPG
  class EventCommand
    attr_accessor :code, :indent, :parameters
    def initialize(code = 0, indent = 0, parameters = [])
      @code = code; @indent = indent; @parameters = parameters
    end
  end
  class System
    class Words
      attr_accessor :gold, :hp, :sp, :attack, :skill
    end
    class Terms
      attr_accessor :gold, :attack, :basic, :params, :etypes, :commands
    end
    attr_accessor :game_title, :currency_unit, :elements, :skill_types, :weapon_types, :armor_types, :equip_types
    attr_accessor :words, :terms, :switches, :variables, :windowskin_name, :title1_name, :battleback1_name
  end
  class Actor
    attr_accessor :id, :name, :nickname, :description, :character_name, :face_name, :battler_name, :note
  end
  class Class
    attr_accessor :id, :name, :note
  end
  class Skill
    attr_accessor :id, :name, :description, :message1, :message2, :icon_name, :note
  end
  class Item
    attr_accessor :id, :name, :description, :icon_name, :note
  end
  class Weapon
    attr_accessor :id, :name, :description, :icon_name, :note
  end
  class Armor
    attr_accessor :id, :name, :description, :icon_name, :note
  end
  class Enemy
    attr_accessor :id, :name, :battler_name, :note
  end
  class State
    attr_accessor :id, :name, :message1, :message2, :message3, :message4, :note
  end
  class MapInfo
    attr_accessor :name
  end
  class Map
    attr_accessor :display_name, :parallax_name, :note, :events
  end
  class Event
    class Page
      attr_accessor :list
    end
    attr_accessor :id, :name, :pages
  end
  class CommonEvent
    attr_accessor :id, :name, :list
  end
  class Troop
    class Page
      attr_accessor :list
    end
    attr_accessor :id, :name, :pages
  end
end

# Load text-hook.rb BEFORE game scripts define Game_Message / Window_Base / Window_Message!
eval(File.read(hook_rb), TOPLEVEL_BINDING, hook_rb)

# Test encoding compatibility directly (no Encoding::CompatibilityError on concatenation!)
concat_res = mk_str("名前:") + RetromTextHook.translate(mk_str("アリス"))
assert_eq(concat_res, mk_str("名前:爱丽丝"), "encoding concat")

# Simulate game scripts defining runtime classes
class ::Window_Base
  attr_reader :contents
  def initialize
    @contents = ::Bitmap.new
  end
  if $__ver >= 3
    def actor_name(n)
      actor = $game_actors[n]
      actor ? actor.name : mk_str("")
    end
    def party_member_name(n)
      actor = $game_party.members[n - 1]
      actor ? actor.name : mk_str("")
    end
    def convert_escape_characters(text)
      res = text.dup
      res.gsub!(/\\N\[(\d+)\]/i) { actor_name($1.to_i) }
      res.gsub!(/\\P\[(\d+)\]/i) { party_member_name($1.to_i) }
      res
    end
    def draw_text_ex(x, y, text)
      converted = convert_escape_characters(text)
      # Slice characters like RGSS3 process_character
      converted.dup.force_encoding(Encoding::UTF_8).each_char do |ch|
        process_normal_character(ch)
      end
      converted
    end
    def process_normal_character(c)
      @contents.text_size(c)
      @contents.draw_text(0, 0, 24, 24, c)
    end
  end
end

if $__ver >= 2
  class ::Game_Message
    attr_accessor :texts
    def initialize
      @texts = []
      @choices = []
    end
    if $__ver >= 3
      def add(text)
        @texts.push(text)
      end
      def all_text
        @texts.join(mk_str("\n"))
      end
    end
    def choices
      @choices
    end
  end
end

class ::Window_Message < ::Window_Base
  attr_reader :last_text
  if $__ver == 1
    def refresh
      @last_text = $game_temp.message_text.dup
      @last_text.gsub!(/\\N\[(\d+)\]/i) { $game_actors[$1.to_i] ? $game_actors[$1.to_i].name : "" }
      @last_text.gsub!(/\\P\[(\d+)\]/i) { $game_party.actors[$1.to_i - 1] ? $game_party.actors[$1.to_i - 1].name : "" }
      # XP draws one UTF-8 character at a time (3-byte ASCII-8BIT slices!)
      @contents.draw_text(0, 0, 40, 32, mk_str("あ"))
      @last_text
    end
  elsif $__ver == 2
    def start_message
      @text = $game_message.texts.join(mk_str("\n"))
      convert_special_characters
      @last_text = @text
    end
    def convert_special_characters
      @text.gsub!(/\\N\[(\d+)\]/i) { $game_actors[$1.to_i] ? $game_actors[$1.to_i].name : "" }
      @text.gsub!(/\\P\[(\d+)\]/i) { $game_party.members[$1.to_i - 1] ? $game_party.members[$1.to_i - 1].name : "" }
      @text
    end
  else
    def start_message
      @last_text = convert_escape_characters($game_message.all_text)
    end
  end
end

# Prepare fixtures for Hook A
ext = ($__ver == 1 ? "rxdata" : ($__ver == 2 ? "rvdata" : "rvdata2"))

sys = RPG::System.new
sys.game_title = mk_str("冒険の書")
sys.currency_unit = mk_str("ゴールド")
sys.elements = [nil, mk_str("炎")]
sys.skill_types = [nil, mk_str("魔法")]
sys.weapon_types = [nil, mk_str("剣")]
sys.armor_types = [nil, mk_str("盾")]
sys.equip_types = [nil, mk_str("盾")]
sys.switches = [nil, mk_str("switch_1")]
sys.variables = [nil, mk_str("switch_1")]
sys.windowskin_name = mk_str("Actor1")
sys.title1_name = mk_str("Actor1")
sys.battleback1_name = mk_str("Actor1")
if $__ver == 1
  w = RPG::System::Words.new
  w.gold = mk_str("ゴールド")
  w.hp = mk_str("体力")
  w.attack = mk_str("攻撃")
  sys.words = w
elsif $__ver == 2
  t = RPG::System::Terms.new
  t.gold = mk_str("ゴールド")
  t.attack = mk_str("攻撃")
  sys.terms = t
else
  t = RPG::System::Terms.new
  t.basic = [mk_str("体力")]
  t.params = [mk_str("攻撃")]
  t.etypes = [mk_str("剣")]
  t.commands = [mk_str("攻撃")]
  sys.terms = t
end

actor = RPG::Actor.new
actor.id = 1; actor.name = mk_str("ハロルド"); actor.nickname = mk_str("伝説の英雄"); actor.description = mk_str("勇者")
actor.character_name = mk_str("Hero_Walk"); actor.face_name = mk_str("Actor1"); actor.battler_name = mk_str("Actor1"); actor.note = mk_str("<boss_tag>")

klass = RPG::Class.new; klass.id = 1; klass.name = mk_str("勇者"); klass.note = mk_str("<boss_tag>")
skill = RPG::Skill.new; skill.id = 1; skill.name = mk_str("火の玉"); skill.description = mk_str("敵に火の玉を放つ")
skill.message1 = mk_str("は火の玉を唱えた！"); skill.message2 = mk_str("激しい炎が燃え上がる！"); skill.icon_name = mk_str("Actor1"); skill.note = mk_str("<boss_tag>")
item = RPG::Item.new; item.id = 1; item.name = mk_str("ポーション"); item.description = mk_str("HPを50回復"); item.icon_name = mk_str("Actor1"); item.note = mk_str("<boss_tag>")
weapon = RPG::Weapon.new; weapon.id = 1; weapon.name = mk_str("鉄の剣"); weapon.description = mk_str("頑丈な剣"); weapon.icon_name = mk_str("Actor1"); weapon.note = mk_str("<boss_tag>")
armor = RPG::Armor.new; armor.id = 1; armor.name = mk_str("皮の盾"); armor.description = mk_str("軽い盾"); armor.icon_name = mk_str("Actor1"); armor.note = mk_str("<boss_tag>")
enemy = RPG::Enemy.new; enemy.id = 1; enemy.name = mk_str("スライム"); enemy.battler_name = mk_str("Actor1"); enemy.note = mk_str("<boss_tag>")
state = RPG::State.new; state.id = 1; state.name = mk_str("毒"); state.message1 = mk_str("は毒に侵された！"); state.message4 = mk_str("毒が治った！"); state.note = mk_str("<boss_tag>")
map_info = RPG::MapInfo.new; map_info.name = mk_str("始まりの村")

# Map with events testing XP 101+401 vs VX/VXA 101(face!)+401, 102 choices, 405 scroll, 320/324, 108/408 comments, 355/655 scripts
page = RPG::Event::Page.new
if $__ver == 1
  page.list = [
    RPG::EventCommand.new(101, 0, [mk_str("XP行1")]),
    RPG::EventCommand.new(401, 0, [mk_str("XP行2")]),
    RPG::EventCommand.new(101, 1, [mk_str("XP長文")]),
    RPG::EventCommand.new(102, 0, [[mk_str("はい"), mk_str("いいえ")], 2]),
    RPG::EventCommand.new(405, 0, [mk_str("スクロール1")]),
    RPG::EventCommand.new(405, 0, [mk_str("スクロール2")]),
    RPG::EventCommand.new(320, 0, [1, mk_str("アリス")]),
    RPG::EventCommand.new(324, 0, [1, mk_str("新ニックネーム")]),
    RPG::EventCommand.new(108, 0, [mk_str("comment_text")]),
    RPG::EventCommand.new(408, 0, [mk_str("comment_text")]),
    RPG::EventCommand.new(355, 0, [mk_str("script_call()")]),
    RPG::EventCommand.new(655, 0, [mk_str("script_call()")]),
  ]
else
  page.list = [
    RPG::EventCommand.new(101, 0, [mk_str("Actor1"), 0, 0, 2]),
    RPG::EventCommand.new(401, 0, [mk_str("VX行1")]),
    RPG::EventCommand.new(401, 0, [mk_str("VX行2")]),
    RPG::EventCommand.new(102, 0, [[mk_str("はい"), mk_str("いいえ")], 2]),
    RPG::EventCommand.new(405, 0, [mk_str("スクロール1")]),
    RPG::EventCommand.new(405, 0, [mk_str("スクロール2")]),
    RPG::EventCommand.new(320, 0, [1, mk_str("アリス")]),
    RPG::EventCommand.new(324, 0, [1, mk_str("新ニックネーム")]),
    RPG::EventCommand.new(108, 0, [mk_str("comment_text")]),
    RPG::EventCommand.new(408, 0, [mk_str("comment_text")]),
    RPG::EventCommand.new(355, 0, [mk_str("script_call()")]),
    RPG::EventCommand.new(655, 0, [mk_str("script_call()")]),
  ]
end
ev = RPG::Event.new; ev.id = 1; ev.name = mk_str("event_meta"); ev.pages = [page]
map = RPG::Map.new; map.display_name = mk_str("王都マップ"); map.parallax_name = mk_str("Actor1"); map.note = mk_str("<boss_tag>"); map.events = { 1 => ev }

ce = RPG::CommonEvent.new; ce.id = 1; ce.name = mk_str("event_meta")
ce.list = [
  ($__ver == 1 ? RPG::EventCommand.new(101, 0, [mk_str("こんにちは")]) : RPG::EventCommand.new(401, 0, [mk_str("こんにちは")])),
]

tr_page = RPG::Troop::Page.new
tr_page.list = [
  ($__ver == 1 ? RPG::EventCommand.new(101, 0, [mk_str("こんにちは")]) : RPG::EventCommand.new(401, 0, [mk_str("こんにちは")])),
]
troop = RPG::Troop.new; troop.id = 1; troop.name = mk_str("event_meta"); troop.pages = [tr_page]

scripts_obj = [[1, mk_str("こんにちは"), mk_str("こんにちは")]]
save_obj = [RPG::Actor.new.tap { |a| a.id = 1; a.name = mk_str("ハロルド") }]

$__fixtures = {
  "Data/System.#{ext}" => { obj: sys, raw: mk_str("RAW_SYSTEM_BYTES") },
  "Data/Actors.#{ext}" => { obj: [nil, actor], raw: mk_str("RAW_ACTORS_BYTES") },
  "Data/Classes.#{ext}" => { obj: [nil, klass], raw: mk_str("") },
  "Data/Skills.#{ext}" => { obj: [nil, skill], raw: mk_str("") },
  "Data/Items.#{ext}" => { obj: [nil, item], raw: mk_str("") },
  "Data/Weapons.#{ext}" => { obj: [nil, weapon], raw: mk_str("") },
  "Data/Armors.#{ext}" => { obj: [nil, armor], raw: mk_str("") },
  "Data/Enemies.#{ext}" => { obj: [nil, enemy], raw: mk_str("") },
  "Data/States.#{ext}" => { obj: [nil, state], raw: mk_str("") },
  "Data/MapInfos.#{ext}" => { obj: { 1 => map_info }, raw: mk_str("") },
  "Data/Map001.#{ext}" => { obj: map, raw: mk_str("") },
  "Data/CommonEvents.#{ext}" => { obj: [nil, ce], raw: mk_str("") },
  "Data/Troops.#{ext}" => { obj: [nil, troop], raw: mk_str("") },
  "Data/Scripts.#{ext}" => { obj: scripts_obj, raw: mk_str("") },
  "Save01.#{ext}" => { obj: save_obj, raw: mk_str("") },
  "Data/Save01.#{ext}" => { obj: save_obj, raw: mk_str("") },
}

# Verify raw=true passthrough NEVER touches data!
assert_eq(load_data("Data/Actors.#{ext}", true), mk_str("RAW_ACTORS_BYTES"), "raw=true passthrough")
assert_eq(Kernel.load_data("Data/System.#{ext}", true), mk_str("RAW_SYSTEM_BYTES"), "Kernel raw=true passthrough")

# Verify Scripts and Save files are NEVER touched!
assert_eq(load_data("Data/Scripts.#{ext}")[0][1], mk_str("こんにちは"), "Scripts untouched")
assert_eq(load_data("Save01.#{ext}")[0].name, mk_str("ハロルド"), "Save untouched")
assert_eq(load_data("Data/Save01.#{ext}")[0].name, mk_str("ハロルド"), "Data/Save untouched")

# Trigger Hook A on all whitelisted data files
sys_loaded = load_data("Data/System.#{ext}")
assert_eq(sys_loaded.game_title, mk_str("冒险之书"), "System.game_title")
assert_eq(sys_loaded.currency_unit, mk_str("金币"), "System.currency_unit")
assert_eq(sys_loaded.elements[1], mk_str("火焰"), "System.elements")
assert_eq(sys_loaded.skill_types[1], mk_str("法术"), "System.skill_types")
assert_eq(sys_loaded.weapon_types[1], mk_str("长剑"), "System.weapon_types")
assert_eq(sys_loaded.armor_types[1], mk_str("盾牌"), "System.armor_types")
assert_eq(sys_loaded.equip_types[1], mk_str("盾牌"), "System.equip_types")
assert_eq(sys_loaded.switches[1], mk_str("switch_1"), "System.switches untouched")
assert_eq(sys_loaded.variables[1], mk_str("switch_1"), "System.variables untouched")
assert_eq(sys_loaded.windowskin_name, mk_str("Actor1"), "System.windowskin_name untouched")
assert_eq(sys_loaded.title1_name, mk_str("Actor1"), "System.title1_name untouched")
assert_eq(sys_loaded.battleback1_name, mk_str("Actor1"), "System.battleback1_name untouched")
if $__ver == 1
  assert_eq(sys_loaded.words.gold, mk_str("金币"), "XP words.gold")
  assert_eq(sys_loaded.words.hp, mk_str("生命"), "XP words.hp")
  assert_eq(sys_loaded.words.attack, mk_str("攻击"), "XP words.attack")
elsif $__ver == 2
  assert_eq(sys_loaded.terms.gold, mk_str("金币"), "VX terms.gold")
  assert_eq(sys_loaded.terms.attack, mk_str("攻击"), "VX terms.attack")
else
  assert_eq(sys_loaded.terms.basic[0], mk_str("生命"), "VXA terms.basic")
  assert_eq(sys_loaded.terms.params[0], mk_str("攻击"), "VXA terms.params")
  assert_eq(sys_loaded.terms.etypes[0], mk_str("长剑"), "VXA terms.etypes")
  assert_eq(sys_loaded.terms.commands[0], mk_str("攻击"), "VXA terms.commands")
end

act_loaded = Kernel.load_data("Data/Actors.#{ext}")[1]
assert_eq(act_loaded.name, mk_str("哈罗德"), "Actor.name")
assert_eq(act_loaded.nickname, mk_str("传说英雄"), "Actor.nickname")
assert_eq(act_loaded.description, mk_str("勇者大人"), "Actor.description")
assert_eq(act_loaded.character_name, mk_str("Hero_Walk"), "Actor.character_name untouched")
assert_eq(act_loaded.face_name, mk_str("Actor1"), "Actor.face_name untouched")
assert_eq(act_loaded.battler_name, mk_str("Actor1"), "Actor.battler_name untouched")
assert_eq(act_loaded.note, mk_str("<boss_tag>"), "Actor.note untouched")

assert_eq(load_data("Data/Classes.#{ext}")[1].name, mk_str("勇者大人"), "Class.name")
assert_eq(load_data("Data/Classes.#{ext}")[1].note, mk_str("<boss_tag>"), "Class.note untouched")
sk_loaded = load_data("Data/Skills.#{ext}")[1]
assert_eq(sk_loaded.name, mk_str("火球术"), "Skill.name")
assert_eq(sk_loaded.description, mk_str("向敌人释放火球"), "Skill.description")
assert_eq(sk_loaded.message1, mk_str("咏唱了火球术！"), "Skill.message1")
assert_eq(sk_loaded.message2, mk_str("烈焰熊熊燃烧！"), "Skill.message2")
assert_eq(sk_loaded.icon_name, mk_str("Actor1"), "Skill.icon_name untouched")
assert_eq(sk_loaded.note, mk_str("<boss_tag>"), "Skill.note untouched")

assert_eq(load_data("Data/Items.#{ext}")[1].name, mk_str("回复药"), "Item.name")
assert_eq(load_data("Data/Items.#{ext}")[1].description, mk_str("恢复50点HP"), "Item.description")
assert_eq(load_data("Data/Items.#{ext}")[1].note, mk_str("<boss_tag>"), "Item.note untouched")
assert_eq(load_data("Data/Weapons.#{ext}")[1].name, mk_str("铁剑"), "Weapon.name")
assert_eq(load_data("Data/Armors.#{ext}")[1].name, mk_str("皮盾"), "Armor.name")
en_loaded = load_data("Data/Enemies.#{ext}")[1]
assert_eq(en_loaded.name, mk_str("史莱姆"), "Enemy.name")
assert_eq(en_loaded.battler_name, mk_str("Actor1"), "Enemy.battler_name untouched")
st_loaded = load_data("Data/States.#{ext}")[1]
assert_eq(st_loaded.name, mk_str("中毒"), "State.name")
assert_eq(st_loaded.message1, mk_str("中毒了！"), "State.message1")
assert_eq(st_loaded.message4, mk_str("毒素消除了！"), "State.message4")
assert_eq(load_data("Data/MapInfos.#{ext}")[1].name, mk_str("起始之村"), "MapInfo.name")

map_loaded = load_data("Data/Map001.#{ext}")
assert_eq(map_loaded.display_name, mk_str("王都地图"), "Map.display_name")
assert_eq(map_loaded.parallax_name, mk_str("Actor1"), "Map.parallax_name untouched")
assert_eq(map_loaded.note, mk_str("<boss_tag>"), "Map.note untouched")
assert_eq(map_loaded.events[1].name, mk_str("event_meta"), "Event.name untouched")

cmds = map_loaded.events[1].pages[0].list
if $__ver == 1
  # XP: 101+401 merged -> 3 lines (101, 401, 401), and 5-line XP長文 paginated into 101+401*3 + 101
  assert_eq(cmds[0].code, 101, "XP block1 cmd0 code")
  assert_eq(cmds[0].parameters[0], mk_str("XP译文1"), "XP block1 line0")
  assert_eq(cmds[1].code, 401, "XP block1 cmd1 code")
  assert_eq(cmds[1].parameters[0], mk_str("XP译文2"), "XP block1 line1")
  assert_eq(cmds[2].code, 401, "XP block1 cmd2 code")
  assert_eq(cmds[2].parameters[0], mk_str("XP译文3"), "XP block1 line2")
  assert_eq(cmds[3].code, 101, "XP page1 cmd0 code")
  assert_eq(cmds[3].parameters[0], mk_str("第1行"), "XP page1 line0")
  assert_eq(cmds[6].code, 401, "XP page1 cmd3 code")
  assert_eq(cmds[6].parameters[0], mk_str("第4行"), "XP page1 line3")
  assert_eq(cmds[7].code, 101, "XP page2 starts new 101")
  assert_eq(cmds[7].indent, 1, "XP page2 preserves indent")
  assert_eq(cmds[7].parameters[0], mk_str("第5行"), "XP page2 line4")
  choice_idx = 8
else
  # VX / VXA: 101.parameters[0] MUST STAY "Actor1" (face graphic filename!)
  assert_eq(cmds[0].code, 101, "VX/VXA cmd0 code")
  assert_eq(cmds[0].parameters[0], mk_str("Actor1"), "VX/VXA 101 face_name NEVER translated")
  assert_eq(cmds[1].code, 401, "VX/VXA cmd1 code")
  if $__ver == 3
    # Scoped by_id hit for Data/Map001.rvdata2\0ev1:p0:1!
    assert_eq(cmds[1].parameters[0], mk_str("专属映射行1"), "VXA scoped by_id line0")
    assert_eq(cmds[2].parameters[0], mk_str("专属映射行2"), "VXA scoped by_id line1")
  else
    assert_eq(cmds[1].parameters[0], mk_str("VX译文1"), "VX 401 block line0")
    assert_eq(cmds[2].parameters[0], mk_str("VX译文2"), "VX 401 block line1")
  end
  choice_idx = 3
end

assert_eq(cmds[choice_idx].code, 102, "102 choice code")
assert_eq(cmds[choice_idx].parameters[0], [mk_str("是"), mk_str("否")], "102 choices")
assert_eq(cmds[choice_idx + 1].code, 405, "405 scroll0 code")
assert_eq(cmds[choice_idx + 1].parameters[0], mk_str("滚动1"), "405 scroll0")
assert_eq(cmds[choice_idx + 2].parameters[0], mk_str("滚动2"), "405 scroll1")
assert_eq(cmds[choice_idx + 3].code, 320, "320 change name")
assert_eq(cmds[choice_idx + 3].parameters[1], mk_str("爱丽丝"), "320 actor name")
assert_eq(cmds[choice_idx + 4].code, 324, "324 change nickname")
assert_eq(cmds[choice_idx + 4].parameters[1], mk_str("新称号"), "324 nickname")
assert_eq(cmds[choice_idx + 5].parameters[0], mk_str("comment_text"), "108 comment untouched")
assert_eq(cmds[choice_idx + 6].parameters[0], mk_str("comment_text"), "408 comment untouched")
assert_eq(cmds[choice_idx + 7].parameters[0], mk_str("script_call()"), "355 script untouched")
assert_eq(cmds[choice_idx + 8].parameters[0], mk_str("script_call()"), "655 script untouched")

ce_loaded = load_data("Data/CommonEvents.#{ext}")[1]
assert_eq(ce_loaded.name, mk_str("event_meta"), "CommonEvent.name untouched")
assert_eq(ce_loaded.list[0].parameters[0], mk_str("你好"), "CommonEvent list translated")

tr_loaded = load_data("Data/Troops.#{ext}")[1]
assert_eq(tr_loaded.name, mk_str("event_meta"), "Troop.name untouched")
assert_eq(tr_loaded.pages[0].list[0].parameters[0], mk_str("你好"), "Troop page list translated")

# Hook B: Runtime display hooks (old Japanese save \N[1] / \P[2], Game_Message, Window_Message, Bitmap pair)
FakeActor = Struct.new(:name)
$game_actors = [nil, FakeActor.new(mk_str("ハロルド")), FakeActor.new(mk_str("テレーゼ"))]
FakeParty = Struct.new(:members, :actors)
$game_party = FakeParty.new([$game_actors[1], $game_actors[2]], [$game_actors[1], $game_actors[2]])

if $__ver >= 3
  rgss_main do
    $game_message = Game_Message.new
    $game_message.add(mk_str("動的メッセージ"))
    assert_eq($game_message.all_text, mk_str("动态台词"), "VXA Game_Message#all_text")

    # Verify Game_Message#choices mutates in place & preserves Array identity for push!
    choices_ref = $game_message.choices
    choices_ref.push(mk_str("選択肢A"))
    assert_eq($game_message.choices.object_id, choices_ref.object_id, "Game_Message#choices identity")
    assert_eq($game_message.choices[0], mk_str("选项A"), "Game_Message#choices translated")

    $game_message.texts.replace([mk_str("\\N[1]と\\P[2]の冒険")])
    wm = Window_Message.new
    wm.start_message
    assert_eq(wm.last_text, mk_str("哈罗德与特蕾莎的冒险"), "VXA old save \\N[1] and \\P[2] fallback")
    # Ensure original save actor object was NOT mutated!
    assert_eq($game_actors[1].name, mk_str("ハロルド"), "old save actor name not mutated")

    # draw_text_ex suppresses Bitmap re-translation during character slicing
    ex_res = wm.draw_text_ex(0, 0, mk_str("文字"))
    assert_eq(ex_res, mk_str("两字文本"), "VXA draw_text_ex")
    assert_eq(wm.contents.drawn, ["两", "字", "文", "本"], "VXA draw_text_ex chars untouched")
  end
else
  Graphics.update
  if $__ver == 1
    FakeTemp = Struct.new(:message_text)
    $game_temp = FakeTemp.new(mk_str("\\N[1]と\\P[2]の冒険"))
    wm = Window_Message.new
    res = wm.refresh
    assert_eq(res, mk_str("哈罗德与特蕾莎的冒险"), "XP old save \\N[1]/\\P[2] fallback")
    assert_eq($game_actors[1].name, mk_str("ハロルド"), "XP old save actor not mutated")
    # Single 3-byte UTF-8 char in ASCII-8BIT ("あ".b) MUST be skipped by Bitmap#draw_text!
    assert_eq(wm.contents.drawn, [mk_str("あ")], "XP single UTF-8 char in ASCII-8BIT not corrupted")
  else
    $game_message = Game_Message.new
    $game_message.texts = [mk_str("\\N[1]と\\P[2]の冒険")]
    choices_ref = $game_message.choices
    choices_ref.push(mk_str("選択肢A"))
    assert_eq($game_message.choices.object_id, choices_ref.object_id, "VX choices identity")
    assert_eq($game_message.choices[0], mk_str("选项A"), "VX choices translated")
    wm = Window_Message.new
    res = wm.start_message
    assert_eq(res, mk_str("哈罗德与特蕾莎的冒险"), "VX old save \\N[1]/\\P[2] fallback")
    assert_eq($game_actors[1].name, mk_str("ハロルド"), "VX old save actor not mutated")
  end
end

# Matched Bitmap#draw_text and Bitmap#text_size tests (all RGSS versions)
bmp = Bitmap.new
bmp.draw_text(Object.new, mk_str("ニューゲーム"))
bmp.draw_text(0, 0, 200, 24, mk_str("コンティニュー"), 1)
bmp.draw_text(0, 0, 100, 24, 999)
bmp.draw_text(0, 0, 40, 24, mk_str("あ")) # 1 char (3 bytes in ASCII-8BIT) -> MUST skip!
bmp.draw_text(0, 0, 40, 24, mk_str("𠮷")) # 1 SMP char (4 bytes in ASCII-8BIT) -> MUST skip!
assert_eq(bmp.drawn[0], mk_str("新游戏"), "Bitmap#draw_text rect form")
assert_eq(bmp.drawn[1], mk_str("继续游戏"), "Bitmap#draw_text xywh form")
assert_eq(bmp.drawn[2], 999, "Bitmap#draw_text numeric passthrough")
assert_eq(bmp.drawn[3], mk_str("あ"), "Bitmap#draw_text skips 1 CJK char")
assert_eq(bmp.drawn[4], mk_str("𠮷"), "Bitmap#draw_text skips 1 SMP char")

sz = bmp.text_size(mk_str("ニューゲーム"))
assert_eq(sz, mk_str("新游戏").bytesize, "Bitmap#text_size matches translated text")
assert_eq(bmp.measured[0], mk_str("新游戏"), "Bitmap#text_size measured translated")
bmp.text_size(mk_str("あ"))
assert_eq(bmp.measured[1], mk_str("あ"), "Bitmap#text_size skips 1 CJK char")
'''

        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            so_path = self._build_fiddle_so(tmp)
            rthk_path = tmp / "translation.rthk"
            rthk_path.write_bytes(rthk_bytes)
            harness_rb = tmp / "harness.rb"
            harness_rb.write_text(ruby_harness, encoding="utf-8")

            for ver in (1, 2, 3):
                with self.subTest(rgss_version=ver):
                    proc = subprocess.run(
                        ["ruby", str(harness_rb), str(so_path), str(rthk_path), str(RECIPE / "text-hook.rb"), str(ver)],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode, 0, msg=f"RGSS{ver} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()

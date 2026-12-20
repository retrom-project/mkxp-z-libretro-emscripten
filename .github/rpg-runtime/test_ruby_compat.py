"""Run the actual legacy Ruby compatibility and Rijndael wfcrypt code installed by the core patch."""

import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


RECIPE = Path(__file__).resolve().parent
ROOT = RECIPE.parents[1]


def module():
    spec = importlib.util.spec_from_file_location("ruby_compat", RECIPE / "patch-ruby-compat.py")
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class RubyCompatTests(unittest.TestCase):
    def test_unknown_or_already_patched_sources_fail_closed(self):
        patch = module()
        source = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text()
        for invalid in (source.replace(patch.ANCHOR, ""), patch.patch_binding(source)):
            with self.assertRaisesRegex(ValueError, "MKXP_RUBY_COMPAT_SOURCE_INVALID"):
                patch.patch_binding(invalid)

    def test_removed_taint_methods_and_integer_aliases_preserve_rgss_semantics(self):
        source = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text()
        patched = module().patch_binding(source)
        scripts = re.findall(r'R"ruby\((.*?)\)ruby"', patched, re.S)
        setup = """
          Object.send(:remove_const, :Fixnum) if Object.const_defined?(:Fixnum)
          Object.send(:remove_const, :Bignum) if Object.const_defined?(:Bignum)
          methods = [:taint, :untaint, :trust, :untrust, :tainted?, :untrusted?]
          methods.each { |name| Object.send(:undef_method, name) if Object.method_defined?(name) }
        """
        checks = """
          raise 'Fixnum' unless Fixnum.equal?(Integer) && 8.is_a?(Fixnum)
          raise 'Bignum' unless Bignum.equal?(Integer) && (1 << 80).is_a?(Bignum)
          [Object.new, Class.new, 'text', 'frozen'.freeze, 1, nil, true, false].each do |object|
            [:taint, :untaint, :trust, :untrust].each do |name|
              raise name.to_s unless object.public_send(name).equal?(object)
              begin
                object.public_send(name, 1)
                raise 'wrong arity accepted'
              rescue ArgumentError
              end
            end
            raise 'tainted' unless object.tainted? == false
            raise 'untrusted' unless object.untrusted? == false
          end
          class SaveScene; end
          raise 'scene identity' unless SaveScene.untaint.equal?(SaveScene)
        """
        result = subprocess.run(["ruby", "-e", setup + "\n".join(scripts) + checks],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_frozen_win32api_and_wfcrypt_wrapper_dispatch(self):
        patch = module()
        source = (ROOT / "mkxp-z/scripts/preload/win32_wrap.rb").read_text(encoding="utf-8")
        patched = patch.patch_win32_wrap(source)
        for invalid in (source.replace(patch.WIN32_OLD, ""), patched):
            with self.assertRaisesRegex(ValueError, "MKXP_WIN32_WRAP_SOURCE_INVALID"):
                patch.patch_win32_wrap(invalid)
        harness = """
          module System
            def self.is_windows?; false; end
            def self.puts(msg); ($logged ||= []) << msg; end
          end
          module Graphics
            def self.update; end
            def self.width; 800; end
            def self.height; 600; end
          end
          class Win32API
            def initialize(*); raise 'no native dll'; end
            def call(*); raise 'native should not run'; end
            def self._mkxp_rijndael_cbc(enc, buf, nb, nk, iv, key, len)
              ($calls ||= []) << [enc, nb, nk, len]
              buf.setbyte(0, buf.getbyte(0) ^ 0xff) if len > 0
              true
            end
          end
        """ + patched + """
          api = Win32API.new('kernel32', 'GetPrivateProfileStringA', 'pppplp', 'l').freeze
          raise 'first call' unless api.call('Game', 'Title', '', ' ' * 16, 16, './Game.ini') == 0
          raise 'second call' unless api.call('Game', 'Title', '', ' ' * 16, 16, './Game.ini') == 0
          raise 'duplicate log' unless $logged.length == 1
          enc = Win32API.new('wfcrypt', 'encrypt', %w(p i i p p l), 'i').freeze
          dec = Win32API.new('WFcrypt.DLL', 'decrypt', %w(p i i p p l), 'i').freeze
          buf = ("A" * 32).b
          iv = ("I" * 32).b
          key = ("K" * 32).b
          raise 'enc failed' unless enc.call(buf, 8, 8, iv, key, 32) == 1
          raise 'enc mutated' unless buf.getbyte(0) == (0x41 ^ 0xff)
          raise 'dec failed' unless dec.call(buf, 8, 8, iv, key, 32) == 1
          raise 'dec restored' unless buf.getbyte(0) == 0x41
          raise 'calls' unless $calls == [[true, 8, 8, 32], [false, 8, 8, 32]]

          mb2wc = Win32API.new('kernel32', 'MultiByteToWideChar', %w(i l p i p i), 'l').freeze
          wc2mb = Win32API.new('kernel32', 'WideCharToMultiByte', %w(i l p i p i p p), 'l').freeze
          msg = "テスト失敗: EventCg.rbdata"
          wlen = mb2wc.call(65001, 0, msg, -1, nil, 0)
          raise "bad wlen #{wlen}" unless wlen == msg.length + 1
          wbuf = ("\\x00" * (wlen * 2)).b
          raise 'mb2wc write' unless mb2wc.call(65001, 0, msg, -1, wbuf, wlen) == wlen
          mlen = wc2mb.call(0, 0, wbuf, -1, nil, 0, nil, nil)
          mbuf = ("\\x00" * mlen).b
          raise 'wc2mb write' unless wc2mb.call(0, 0, wbuf, -1, mbuf, mlen, nil, nil) == mlen
          roundtrip = mbuf.delete_suffix("\\x00".b).force_encoding(Encoding::UTF_8)
          raise "roundtrip #{roundtrip.inspect}" unless roundtrip == msg

          sjis = "日本語タイトル".encode(Encoding::Windows_31J)
          swlen = mb2wc.call(0, 0, sjis, -1, nil, 0)
          swbuf = ("\\x00" * (swlen * 2)).b
          mb2wc.call(0, 0, sjis, -1, swbuf, swlen)
          smlen = wc2mb.call(65001, 0, swbuf, -1, nil, 0, nil, nil)
          smbuf = ("\\x00" * smlen).b
          wc2mb.call(65001, 0, swbuf, -1, smbuf, smlen, nil, nil)
          decoded = smbuf.delete_suffix("\\x00".b).force_encoding(Encoding::UTF_8)
          raise "sjis decode #{decoded.inspect}" unless decoded == "日本語タイトル"

          # Path-prefixed DLLs (e.g. System/WFExit) must not raise NameError.
          wfexit = Win32API.new('System/WFExit', 'hookExit', 'v', 'l')
          raise 'wfexit call' unless wfexit.call == 0
          # Lib/BackgroundRunning is implemented and keeps focus/input alive.
          bg_start = Win32API.new('Lib\\BackgroundRunning.dll', 'Start', 'v', 'l')
          bg_focus = Win32API.new('Lib/BackgroundRunning', 'OnFocus', 'v', 'l')
          raise 'bg start' unless bg_start.call == 1 && bg_focus.call == 1

          # WFGallery case-insensitive dispatch (encrypt/decrypt/hash)
          class Win32API
            def self._mkxp_hash(algo, src, out, len, raw)
              ($hash_calls ||= []) << [algo, len, raw]
              out.setbyte(0, raw ? 0xab : 0x61)
              true
            end
            def self._mkxp_tktk_blend_blt(dst, x, y, src, rx, ry, rw, rh, bt, op)
              ($tktk_calls ||= []) << [:blend, dst.object_id, x, y, src.object_id, rx, ry, rw, rh, bt, op]
              true
            end
            def self._mkxp_tktk_blur(bmp, r); ($tktk_calls ||= []) << [:blur, r]; true; end
            def self._mkxp_tktk_change_tone(bmp, r, g, b, s); ($tktk_calls ||= []) << [:tone, r, g, b, s]; true; end
            def self._mkxp_tktk_clip_mask(dst, m, x, y, o); ($tktk_calls ||= []) << [:clip, x, y, o]; true; end
            def self._mkxp_tktk_mosaic(bmp, rx, ry, rw, rh, mw, mh); ($tktk_calls ||= []) << [:mosaic, mw, mh]; true; end
            def self._mkxp_tktk_get_pixels(bmp, buf, sz); buf.setbyte(0, 0x55); true; end
            def self._mkxp_tktk_set_pixels(bmp, buf, sz); ($tktk_calls ||= []) << [:setpx, sz]; true; end
            def self._mkxp_tktk_encode_png(bmp, lvl); "\\x89PNG".b; end
          end
          class Bitmap
            attr_reader :width, :height, :inverted
            def initialize(w, h); @width = w; @height = h; @disposed = false; @inverted = false; end
            def disposed?; @disposed; end
            def _kgl_invert; @inverted = true; end
          end
          wfg_enc = Win32API.new('WFGallery', 'encrypt', %w(p i i p p l), 'i')
          wfg_sha = Win32API.new('wfgallery.dll', 'sha512digest', %w(p p l), 'i')
          wfg_md5b = Win32API.new('WFGALLERY', 'md5hash', %w(p p l), 'i')
          raise 'wfg_enc' unless wfg_enc.call(buf, 8, 8, iv, key, 32) == 1
          hout = ("\\x00" * 129).b
          raise 'wfg_sha' unless wfg_sha.call("abc", hout, 3) == 1 && hout.getbyte(0) == 0x61
          bout = ("\\x00" * 16).b
          raise 'wfg_md5b' unless wfg_md5b.call("abc", bout, 3) == 1 && bout.getbyte(0) == 0xab
          raise 'hash_calls' unless $hash_calls == [[2, 3, false], [0, 3, true]]

          # TKTK_Bitmap / Hn_Rg_Bitmap / Hn_Rx_Bitmap
          b1 = Bitmap.new(16, 16)
          b2 = Bitmap.new(8, 8)
          raise 'tktk blend' unless Win32API.new('tktk_bitmap', 'BlendBlt', 'n i i n i i i i i i', 'i').call(b1.object_id, 1, 2, b2.object_id, 0, 0, 8, 8, 3, 255) == 0
          raise 'hn invert' unless Win32API.new('hn_rg_bitmap', 'InvertColor', 'n', 'i').call(b1.object_id) == 0 && b1.inverted
          raise 'hn blur' unless Win32API.new('hn_rx_bitmap', 'Blur', 'n i', 'i').call(b1.object_id, 2) == 0
          raise 'tktk tone' unless Win32API.new('TKTK_Bitmap', 'ChangeTone', 'n i i i i', 'i').call(b1.object_id, 10, -20, 30, 1) == 0
          raise 'tktk clip' unless Win32API.new('tktk_bitmap', 'ClipMask', 'n n i i i', 'i').call(b1.object_id, b2.object_id, 0, 0, 0) == 0
          raise 'tktk mosaic' unless Win32API.new('tktk_bitmap', 'Mosaic', 'n i i i i i i', 'i').call(b1.object_id, 0, 0, 16, 16, 4, 4) == 0
          pbuf = ("\\x00" * 1024).b
          raise 'tktk getpx' unless Win32API.new('tktk_bitmap', 'GetPixelData', 'n p i', 'i').call(b1.object_id, pbuf, 1024) == 0 && pbuf.getbyte(0) == 0x55
          raise 'tktk setpx' unless Win32API.new('tktk_bitmap', 'SetPixelData', 'n p i', 'i').call(b1.object_id, pbuf, 1024) == 0
          raise 'tktk chgsize' unless Win32API.new('tktk_bitmap', 'ChangeSize', 'n i i', 'i').call(b1.object_id, 32, 24) == 0 && b1.width == 32 && b1.height == 24
          raise 'tktk addr' unless Win32API.new('tktk_bitmap', 'GetAddress', 'n', 'n').call(b1.object_id) == b1.object_id
          raise 'tktk ver' unless Win32API.new('tktk_bitmap', 'Version', 'v', 'i').call == 0x00010206

          # Steamworks C API stubs (steam_api & steam_api64)
          raise 'steam restart' unless Win32API.new('steam_api', 'SteamAPI_RestartAppIfNecessary', 'l', 'i').call(12345) == 0
          raise 'steam init' unless Win32API.new('steam_api', 'SteamAPI_Init', 'v', 'i').call == 1
          raise 'steam sub' unless Win32API.new('steam_api64', 'SteamAPI_ISteamApps_BIsSubscribed', 'p', 'i').call(1) == 1
          ach_out = "\\x00".b
          raise 'steam setach' unless Win32API.new('steam_api', 'SteamAPI_ISteamUserStats_SetAchievement', 'pp', 'i').call(1, 'ACH_1') == 1
          raise 'steam getach' unless Win32API.new('steam_api', 'SteamAPI_ISteamUserStats_GetAchievement', 'ppp', 'i').call(1, 'ACH_1', ach_out) == 1 && ach_out.getbyte(0) == 1
          raise 'steam clrach' unless Win32API.new('steam_api', 'SteamAPI_ISteamUserStats_ClearAchievement', 'pp', 'i').call(1, 'ACH_1') == 1
          raise 'steam getach2' unless Win32API.new('steam_api', 'SteamAPI_ISteamUserStats_GetAchievement', 'ppp', 'i').call(1, 'ACH_1', ach_out) == 1 && ach_out.getbyte(0) == 0

          # Standard User32 window/desktop geometry helpers.
          fw = Win32API.new('user32', 'FindWindow', 'pp', 'l')
          raise 'FindWindow' unless fw.call('RGSS Player', 'Title') == 42
          gdw = Win32API.new('user32', 'GetDesktopWindow', 'v', 'l')
          raise 'GetDesktopWindow' unless gdw.call == 1
          gwr = Win32API.new('user32', 'GetWindowRect', 'lp', 'i')
          rect = [0, 0, 0, 0].pack('l4')
          raise 'GetWindowRect' unless gwr.call(42, rect) == 1 && rect.unpack('l4') == [0, 0, 800, 600]
          gsm = Win32API.new('user32', 'GetSystemMetrics', 'i', 'i')
          raise 'GetSystemMetrics' unless gsm.call(0) == 800 && gsm.call(1) == 600
          spi = Win32API.new('user32', 'SystemParametersInfo', 'iipi', 'i')
          work = [0, 0, 0, 0].pack('l4')
          raise 'SystemParametersInfo' unless spi.call(0x30, 0, work, 0) == 1 && work.unpack('l4') == [0, 0, 800, 600]
        """
        result = subprocess.run(["ruby", "-e", harness], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wasi_and_filesystem_case_insensitive_patches(self):
        patch = module()
        fs_src = (ROOT / "mkxp-z/src/filesystem/filesystem.cpp").read_text(encoding="utf-8")
        fs_patched = patch.patch_filesystem(fs_src)
        self.assertIn("data.p->pathCache.insert(lowerCase, mixedCase);", fs_patched)
        self.assertIn(patch.FS_WRITE_PARENT_NEW, fs_patched)
        self.assertNotIn(patch.FS_WRITE_PARENT_OLD, fs_patched)
        self.assertIn(patch.FS_ROOT_FONT_NEW, fs_patched)
        for invalid in (
            fs_src.replace(patch.FS_DIR_CACHE_OLD, ""),
            fs_src.replace(patch.FS_WRITE_PARENT_OLD, ""),
            fs_src.replace(patch.FS_ROOT_FONT_OLD, ""),
            fs_patched,
        ):
            with self.assertRaisesRegex(ValueError, "MKXP_FILESYSTEM_SOURCE_INVALID"):
                patch.patch_filesystem(invalid)

        wasi_src = (ROOT / "mkxp-z/binding-sandbox/wasi.cpp").read_text(encoding="utf-8")
        wasi_patched = patch.patch_wasi(wasi_src)
        self.assertIn("mkxp_retro::fs->desensitize(joined_path.c_str())", wasi_patched)
        self.assertIn("mkxp_retro::fs->desensitize(parent.c_str())", wasi_patched)
        for invalid in (wasi_src.replace(patch.WASI_JOIN_OLD, ""), wasi_patched):
            with self.assertRaisesRegex(ValueError, "MKXP_WASI_SOURCE_INVALID"):
                patch.patch_wasi(invalid)

        rgssad_src = (ROOT / "mkxp-z/src/crypto/rgssad.cpp").read_text(encoding="utf-8")
        rgssad_patched = patch.patch_rgssad(rgssad_src)
        self.assertIn('memcmp(header, "Fux2Pack", 8) == 0', rgssad_patched)
        self.assertIn("retrom_rgssad::recoverAndParseV1", rgssad_patched)
        for invalid in (rgssad_src.replace(patch.RGSS3_OLD, ""), rgssad_src.replace(patch.RGSS1_OPEN_OLD, ""), rgssad_patched):
            with self.assertRaisesRegex(ValueError, "MKXP_RGSSAD_SOURCE_INVALID"):
                patch.patch_rgssad(invalid)

        cfg_src = (ROOT / "mkxp-z/src/config.cpp").read_text(encoding="utf-8")
        cfg_patched = patch.patch_config(cfg_src)
        match = re.search(r"(namespace retrom_ini \{[\s\S]*?\} // namespace retrom_ini)", cfg_patched)
        self.assertIsNotNone(match)
        for invalid in (cfg_src.replace(patch.CONFIG_INI_OLD, ""), cfg_patched):
            with self.assertRaisesRegex(ValueError, "MKXP_CONFIG_SOURCE_INVALID"):
                patch.patch_config(invalid)
        harness = (
            "#include <cassert>\n#include <cstdint>\n#include <string>\n"
            + match.group(1)
            + r'''
int main() {
    // UTF-16LE BOM Game.ini with RTP=RPGVXAce
    const char le_raw[] = {'\xFF', '\xFE', '[', 0, 'G', 0, 'a', 0, 'm', 0, 'e', 0, ']', 0, '\r', 0, '\n', 0,
                           'R', 0, 'T', 0, 'P', 0, '=', 0, 'R', 0, 'P', 0, 'G', 0, 'V', 0, 'X', 0, 'A', 0, 'c', 0, 'e', 0, '\r', 0, '\n', 0};
    std::string le(le_raw, sizeof(le_raw));
    assert(retrom_ini::decode_utf16_or_raw(le) == "[Game]\r\nRTP=RPGVXAce\r\n");
    // UTF-16BE BOM
    const char be_raw[] = {'\xFE', '\xFF', 0, '[', 0, 'G', 0, 'a', 0, 'm', 0, 'e', 0, ']'};
    std::string be(be_raw, sizeof(be_raw));
    assert(retrom_ini::decode_utf16_or_raw(be) == "[Game]");
    // UTF-8 BOM stripped
    std::string u8("\xEF\xBB\xBF[Game]\nRTP=RPGVXAce\n");
    assert(retrom_ini::decode_utf16_or_raw(u8) == "[Game]\nRTP=RPGVXAce\n");
    // Raw ASCII / Shift-JIS preserved
    std::string raw("[Game]\nRTP=Standard\n");
    assert(retrom_ini::decode_utf16_or_raw(raw) == raw);
    return 0;
}
'''
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "ini_check.cpp"
            exe = Path(temporary) / "ini_check"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_native_hash_and_tktk_bitmap_and_rgssad_v1_recovery(self):
        patch = module()
        source = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text(encoding="utf-8")
        patched = patch.patch_binding(source)
        hash_match = re.search(r"(namespace retrom_hash \{[\s\S]*?\} // namespace retrom_hash)", patched)
        tktk_match = re.search(r"(namespace retrom_tktk \{[\s\S]*?\} // namespace retrom_tktk)", patched)
        self.assertIsNotNone(hash_match)
        self.assertIsNotNone(tktk_match)
        harness = (
            "#include <algorithm>\n#include <cassert>\n#include <cstdint>\n#include <cstring>\n"
            "#include <string>\n#include <vector>\n#include <zlib.h>\n"
            + hash_match.group(1)
            + "\n"
            + tktk_match.group(1)
            + r'''
int main() {
    // MD5 / SHA-1 / SHA-512 official vectors
    uint8_t out[129] = {};
    assert(retrom_hash::compute(0, (const uint8_t *)"", 0, out, 33, false));
    assert(std::string((char *)out, 32) == "d41d8cd98f00b204e9800998ecf8427e");
    assert(retrom_hash::compute(0, (const uint8_t *)"abc", 3, out, 33, false));
    assert(std::string((char *)out, 32) == "900150983cd24fb0d6963f7d28e17f72");
    assert(retrom_hash::compute(1, (const uint8_t *)"abc", 3, out, 41, false));
    assert(std::string((char *)out, 40) == "a9993e364706816aba3e25717850c26c9cd0d89d");
    assert(retrom_hash::compute(2, (const uint8_t *)"abc", 3, out, 129, false));
    assert(std::string((char *)out, 128) ==
           "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
           "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f");
    // Multi-block >128 bytes SHA-512 vector ("abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu")
    const char *long_msg = "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";
    assert(retrom_hash::compute(2, (const uint8_t *)long_msg, strlen(long_msg), out, 129, false));
    assert(std::string((char *)out, 128) ==
           "8e959b75dae313da8cf4f72814fc143f8f7779c6eb9f7fa17299aeadb6889018"
           "501d289e4900f7e4331b99dec4b5433ac7d329eeb6dd26545e96e55b874be909");

    // TKTK_Bitmap BlendBlt Multiply (mode 3) with alpha premultiply and out_a=255
    uint8_t dst[4] = {200, 100, 50, 255};
    uint8_t src[4] = {128, 255, 128, 255};
    retrom_tktk::blend_blt(dst, 1, 1, 0, 0, src, 1, 1, 0, 0, 1, 1, 3, 255);
    assert(dst[0] == (200 * 128) / 255 && dst[1] == 100 && dst[2] == (50 * 128) / 255 && dst[3] == 255);

    // ClipMask: inside multiplies mask alpha, outside multiplies outer alpha
    uint8_t c_dst[2 * 4] = {10, 20, 30, 200, 40, 50, 60, 200};
    uint8_t c_msk[1 * 4] = {0, 0, 0, 128};
    retrom_tktk::clip_mask(c_dst, 2, 1, c_msk, 1, 1, 0, 0, 0);
    assert(c_dst[3] == (200 * 128) / 255 && c_dst[7] == 0);

    // ChangeTone proportional formula + simplify
    uint8_t t_px[2 * 4] = {100, 100, 100, 255, 100, 100, 100, 0};
    retrom_tktk::change_tone(t_px, 2, 1, 128, -128, 0, 1);
    assert(t_px[0] == 100 + (((255 - 100) * 128) >> 8));
    assert(t_px[1] == ((100 * 128) >> 8));
    assert(t_px[2] == 100);
    assert(t_px[4] == 100); // skipped because alpha==0 and simplify==1

    // RGBA <-> BGRA bottom-up roundtrip
    uint8_t rgba[2 * 2 * 4] = {
        1, 2, 3, 4,   5, 6, 7, 8,
        9, 10, 11, 12, 13, 14, 15, 16,
    };
    uint8_t bgra[2 * 2 * 4], back[2 * 2 * 4];
    retrom_tktk::rgba_to_bgra_bottom_up(rgba, bgra, 2, 2);
    // Bottom row (9,10,11,12) should be first in BGRA as (11,10,9,12)
    assert(bgra[0] == 11 && bgra[1] == 10 && bgra[2] == 9 && bgra[3] == 12);
    retrom_tktk::bgra_bottom_up_to_rgba(bgra, back, 2, 2);
    assert(std::memcmp(rgba, back, sizeof(rgba)) == 0);

    // PNG encode produces valid PNG signature + IHDR + IDAT + IEND
    std::vector<uint8_t> png;
    assert(retrom_tktk::encode_png(rgba, 2, 2, 6, png));
    assert(png.size() > 33 && png[0] == 0x89 && png[1] == 'P' && png[2] == 'N' && png[3] == 'G');
    return 0;
}
'''
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "hash_tktk_check.cpp"
            exe = Path(temporary) / "hash_tktk_check"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-lz", "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

        # Verify custom-key RGSSAD v1 auto-recovery standalone
        rgssad_src = (ROOT / "mkxp-z/src/crypto/rgssad.cpp").read_text(encoding="utf-8")
        rgssad_patched = patch.patch_rgssad(rgssad_src)
        rg_match = re.search(r"(namespace retrom_rgssad \{[\s\S]*?\} // namespace retrom_rgssad)", rgssad_patched)
        self.assertIsNotNone(rg_match)
        rg_harness = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

typedef int64_t PHYSFS_sint64;
typedef uint64_t PHYSFS_uint64;
struct PHYSFS_Io {
    const uint8_t *buf;
    int64_t len;
    int64_t pos;
    PHYSFS_sint64 (*read)(PHYSFS_Io *io, void *dst, PHYSFS_uint64 n);
    int (*seek)(PHYSFS_Io *io, PHYSFS_uint64 off);
    PHYSFS_sint64 (*tell)(PHYSFS_Io *io);
    PHYSFS_sint64 (*length)(PHYSFS_Io *io);
};
static PHYSFS_sint64 mem_read(PHYSFS_Io *io, void *dst, PHYSFS_uint64 n) {
    int64_t avail = io->len - io->pos;
    if (avail <= 0) return 0;
    if ((int64_t)n > avail) n = (PHYSFS_uint64)avail;
    std::memcpy(dst, io->buf + io->pos, n);
    io->pos += (int64_t)n;
    return (PHYSFS_sint64)n;
}
static int mem_seek(PHYSFS_Io *io, PHYSFS_uint64 off) {
    if ((int64_t)off > io->len) return 0;
    io->pos = (int64_t)off;
    return 1;
}
static PHYSFS_sint64 mem_tell(PHYSFS_Io *io) { return io->pos; }
static PHYSFS_sint64 mem_length(PHYSFS_Io *io) { return io->len; }
#define IO_READ(io, dest, size) ((io)->read((io), (dest), (size)) == (PHYSFS_sint64)(size))
static bool readUint32(PHYSFS_Io *io, uint32_t &result) {
    uint8_t b[4];
    if (io->read(io, b, 4) != 4) return false;
    result = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
    return true;
}
static inline uint32_t advanceMagic(uint32_t &magic) { uint32_t old = magic; magic = magic * 7 + 3; return old; }
template <typename K, typename V> struct BoostHash : std::map<K, V> { void insert(const K &k, const V &v) { (*this)[k] = v; } };
template <typename K> using BoostSet = std::set<K>;
struct RGSS_entryData { int64_t offset; uint64_t size; uint32_t startMagic; };
struct RGSS_archiveData { BoostHash<std::string, RGSS_entryData> entryHash; BoostHash<std::string, BoostSet<std::string>> dirHash; };
static void processDirectories(RGSS_archiveData *, BoostSet<std::string> &, char *, uint32_t) {}
''' + rg_match.group(1) + r'''
static std::vector<uint8_t> build_archive(uint32_t init_magic, const std::vector<std::pair<std::string, std::string>> &files) {
    std::vector<uint8_t> out = {'R','G','S','S','A','D',0,1};
    uint32_t m = init_magic;
    auto push_u32 = [&](uint32_t v) {
        out.push_back(v & 0xff); out.push_back((v >> 8) & 0xff);
        out.push_back((v >> 16) & 0xff); out.push_back((v >> 24) & 0xff);
    };
    for (const auto &kv : files) {
        push_u32((uint32_t)kv.first.size() ^ advanceMagic(m));
        for (char c : kv.first) out.push_back((uint8_t)((uint8_t)c ^ (advanceMagic(m) & 0xff)));
        push_u32((uint32_t)kv.second.size() ^ advanceMagic(m));
        uint32_t fm = m;
        for (size_t i = 0; i < kv.second.size(); ++i) {
            uint8_t kbyte = (uint8_t)((fm >> ((i % 4) * 8)) & 0xff);
            out.push_back((uint8_t)kv.second[i] ^ kbyte);
            if ((i % 4) == 3) advanceMagic(fm);
        }
    }
    return out;
}
int main() {
    auto custom = build_archive(0x8640060cu, {{"Data\\Actors.rxdata", "hello"}, {"Graphics\\Titles\\001.png", "world123"}});
    PHYSFS_Io io{custom.data(), (int64_t)custom.size(), 0, mem_read, mem_seek, mem_tell, mem_length};
    retrom_rgssad::BufferedIo bio(&io, io.len);
    RGSS_archiveData data;
    assert(!retrom_rgssad::tryParseV1(bio, 0xDEADCAFEu, &data));
    uint32_t rec = 0;
    assert(retrom_rgssad::recoverAndParseV1(bio, &data, rec));
    assert(rec == 0x8640060cu);
    assert(data.entryHash.count("Data/Actors.rxdata") == 1 && data.entryHash["Data/Actors.rxdata"].size == 5);
    assert(data.entryHash.count("Graphics/Titles/001.png") == 1 && data.entryHash["Graphics/Titles/001.png"].size == 8);
    // Standard key still works directly in a single pass
    auto std_arch = build_archive(0xDEADCAFEu, {{"Data\\Scripts.rxdata", "abc"}});
    PHYSFS_Io io2{std_arch.data(), (int64_t)std_arch.size(), 0, mem_read, mem_seek, mem_tell, mem_length};
    retrom_rgssad::BufferedIo bio2(&io2, io2.len);
    RGSS_archiveData data2;
    assert(retrom_rgssad::tryParseV1(bio2, 0xDEADCAFEu, &data2));
    assert(data2.entryHash.count("Data/Scripts.rxdata") == 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "rgssad_check.cpp"
            exe = Path(temporary) / "rgssad_check"
            cpp.write_text(rg_harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_native_rijndael_cbc_matches_nist_vectors_and_all_block_key_sizes(self):
        patch = module()
        source = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text(encoding="utf-8")
        patched = patch.patch_binding(source)
        match = re.search(r"(namespace retrom_rijndael \{[\s\S]*?\} // namespace retrom_rijndael)", patched)
        self.assertIsNotNone(match)
        harness = (
            "#include <cassert>\n#include <cstdint>\n#include <cstring>\n#include <vector>\n"
            + match.group(1)
            + r'''
int main() {
    // NIST SP 800-38A F.2.1 CBC-AES128-Encrypt / F.2.2 Decrypt (2 blocks)
    const uint8_t k128[16] = {0x2b,0x7e,0x15,0x16,0x28,0xae,0xd2,0xa6,0xab,0xf7,0x15,0x88,0x09,0xcf,0x4f,0x3c};
    const uint8_t iv128[16] = {0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0a,0x0b,0x0c,0x0d,0x0e,0x0f};
    const uint8_t pt128[32] = {
        0x6b,0xc1,0xbe,0xe2,0x2e,0x40,0x9f,0x96,0xe9,0x3d,0x7e,0x11,0x73,0x93,0x17,0x2a,
        0xae,0x2d,0x8a,0x57,0x1e,0x03,0xac,0x9c,0x9e,0xb7,0x6f,0xac,0x45,0xaf,0x8e,0x51,
    };
    const uint8_t ct128[32] = {
        0x76,0x49,0xab,0xac,0x81,0x19,0xb2,0x46,0xce,0xe9,0x8e,0x9b,0x12,0xe9,0x19,0x7d,
        0x50,0x86,0xcb,0x9b,0x50,0x72,0x19,0xee,0x95,0xdb,0x11,0x3a,0x91,0x76,0x78,0xb2,
    };
    uint8_t buf[32];
    std::memcpy(buf, pt128, 32);
    assert(retrom_rijndael::cbc_transform(true, buf, 32, 4, 4, iv128, k128));
    assert(std::memcmp(buf, ct128, 32) == 0);
    assert(retrom_rijndael::cbc_transform(false, buf, 32, 4, 4, iv128, k128));
    assert(std::memcmp(buf, pt128, 32) == 0);

    // NIST SP 800-38A F.2.5 CBC-AES256-Encrypt / F.2.6 Decrypt (1 block)
    const uint8_t k256[32] = {
        0x60,0x3d,0xeb,0x10,0x15,0xca,0x71,0xbe,0x2b,0x73,0xae,0xf0,0x85,0x7d,0x77,0x81,
        0x1f,0x35,0x2c,0x07,0x3b,0x61,0x08,0xd7,0x2d,0x98,0x10,0xa3,0x09,0x14,0xdf,0xf4,
    };
    const uint8_t ct256[16] = {
        0xf5,0x8c,0x4c,0x04,0xd6,0xe5,0xf1,0xba,0x77,0x9e,0xab,0xfb,0x5f,0x7b,0xfb,0xd6,
    };
    std::memcpy(buf, pt128, 16);
    assert(retrom_rijndael::cbc_transform(true, buf, 16, 4, 8, iv128, k256));
    assert(std::memcmp(buf, ct256, 16) == 0);
    assert(retrom_rijndael::cbc_transform(false, buf, 16, 4, 8, iv128, k256));
    assert(std::memcmp(buf, pt128, 16) == 0);

    // All 9 Rijndael (Nb, Nk) combinations in {4, 6, 8} x {4, 6, 8}
    const int sizes[3] = {4, 6, 8};
    uint8_t iv[32], key[32];
    for (int i = 0; i < 32; ++i) { iv[i] = (uint8_t)(i * 7 + 3); key[i] = (uint8_t)(i * 13 + 5); }
    for (int nb : sizes) {
        for (int nk : sizes) {
            size_t len = (size_t)nb * 4 * 3;
            std::vector<uint8_t> orig(len), work(len);
            for (size_t i = 0; i < len; ++i) orig[i] = (uint8_t)((i * 29 + nb * 3 + nk) & 0xff);
            work = orig;
            assert(retrom_rijndael::cbc_transform(true, work.data(), len, nb, nk, iv, key));
            assert(work != orig);
            assert(retrom_rijndael::cbc_transform(false, work.data(), len, nb, nk, iv, key));
            assert(work == orig);
        }
    }
    // Reject invalid block/key sizes and unaligned lengths
    assert(!retrom_rijndael::cbc_transform(true, buf, 16, 5, 4, iv, key));
    assert(!retrom_rijndael::cbc_transform(true, buf, 16, 4, 5, iv, key));
    assert(!retrom_rijndael::cbc_transform(true, buf, 15, 4, 4, iv, key));
    assert(retrom_rijndael::cbc_transform(true, nullptr, 0, 8, 8, iv, key));
    return 0;
}
'''
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "rijndael_check.cpp"
            exe = Path(temporary) / "rijndael_check"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_native_hash_and_tktk_bitmap_and_rgssad_v1_recovery(self):
        patch = module()
        source = (ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text(encoding="utf-8")
        patched = patch.patch_binding(source)
        hash_match = re.search(r"(namespace retrom_hash \{[\s\S]*?\} // namespace retrom_hash)", patched)
        tktk_match = re.search(r"(namespace retrom_tktk \{[\s\S]*?\} // namespace retrom_tktk)", patched)
        self.assertIsNotNone(hash_match)
        self.assertIsNotNone(tktk_match)
        harness = (
            "#include <algorithm>\n#include <cassert>\n#include <cstdint>\n#include <cstring>\n"
            "#include <string>\n#include <vector>\n#include <zlib.h>\n"
            + hash_match.group(1)
            + "\n"
            + tktk_match.group(1)
            + r'''
int main() {
    // MD5 / SHA-1 / SHA-512 official vectors
    uint8_t out[129] = {};
    assert(retrom_hash::compute(0, (const uint8_t *)"", 0, out, 33, false));
    assert(std::string((char *)out, 32) == "d41d8cd98f00b204e9800998ecf8427e");
    assert(retrom_hash::compute(0, (const uint8_t *)"abc", 3, out, 33, false));
    assert(std::string((char *)out, 32) == "900150983cd24fb0d6963f7d28e17f72");
    assert(retrom_hash::compute(1, (const uint8_t *)"abc", 3, out, 41, false));
    assert(std::string((char *)out, 40) == "a9993e364706816aba3e25717850c26c9cd0d89d");
    assert(retrom_hash::compute(2, (const uint8_t *)"abc", 3, out, 129, false));
    assert(std::string((char *)out, 128) ==
           "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
           "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f");
    // Multi-block >128 bytes SHA-512 vector ("abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu")
    const char *long_msg = "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";
    assert(retrom_hash::compute(2, (const uint8_t *)long_msg, strlen(long_msg), out, 129, false));
    assert(std::string((char *)out, 128) ==
           "8e959b75dae313da8cf4f72814fc143f8f7779c6eb9f7fa17299aeadb6889018"
           "501d289e4900f7e4331b99dec4b5433ac7d329eeb6dd26545e96e55b874be909");

    // TKTK_Bitmap BlendBlt Multiply (mode 3) with alpha premultiply and out_a=255
    uint8_t dst[4] = {200, 100, 50, 255};
    uint8_t src[4] = {128, 255, 128, 255};
    retrom_tktk::blend_blt(dst, 1, 1, 0, 0, src, 1, 1, 0, 0, 1, 1, 3, 255);
    assert(dst[0] == (200 * 128) / 255 && dst[1] == 100 && dst[2] == (50 * 128) / 255 && dst[3] == 255);

    // ClipMask: inside multiplies mask alpha, outside multiplies outer alpha
    uint8_t c_dst[2 * 4] = {10, 20, 30, 200, 40, 50, 60, 200};
    uint8_t c_msk[1 * 4] = {0, 0, 0, 128};
    retrom_tktk::clip_mask(c_dst, 2, 1, c_msk, 1, 1, 0, 0, 0);
    assert(c_dst[3] == (200 * 128) / 255 && c_dst[7] == 0);

    // ChangeTone proportional formula + simplify
    uint8_t t_px[2 * 4] = {100, 100, 100, 255, 100, 100, 100, 0};
    retrom_tktk::change_tone(t_px, 2, 1, 128, -128, 0, 1);
    assert(t_px[0] == 100 + (((255 - 100) * 128) >> 8));
    assert(t_px[1] == ((100 * 128) >> 8));
    assert(t_px[2] == 100);
    assert(t_px[4] == 100); // skipped because alpha==0 and simplify==1

    // RGBA <-> BGRA bottom-up roundtrip
    uint8_t rgba[2 * 2 * 4] = {
        1, 2, 3, 4,   5, 6, 7, 8,
        9, 10, 11, 12, 13, 14, 15, 16,
    };
    uint8_t bgra[2 * 2 * 4], back[2 * 2 * 4];
    retrom_tktk::rgba_to_bgra_bottom_up(rgba, bgra, 2, 2);
    // Bottom row (9,10,11,12) should be first in BGRA as (11,10,9,12)
    assert(bgra[0] == 11 && bgra[1] == 10 && bgra[2] == 9 && bgra[3] == 12);
    retrom_tktk::bgra_bottom_up_to_rgba(bgra, back, 2, 2);
    assert(std::memcmp(rgba, back, sizeof(rgba)) == 0);

    // PNG encode produces valid PNG signature + IHDR + IDAT + IEND
    std::vector<uint8_t> png;
    assert(retrom_tktk::encode_png(rgba, 2, 2, 6, png));
    assert(png.size() > 33 && png[0] == 0x89 && png[1] == 'P' && png[2] == 'N' && png[3] == 'G');
    return 0;
}
'''
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "hash_tktk_check.cpp"
            exe = Path(temporary) / "hash_tktk_check"
            cpp.write_text(harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-lz", "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

        # Verify custom-key RGSSAD v1 auto-recovery standalone
        rgssad_src = (ROOT / "mkxp-z/src/crypto/rgssad.cpp").read_text(encoding="utf-8")
        rgssad_patched = patch.patch_rgssad(rgssad_src)
        rg_match = re.search(r"(namespace retrom_rgssad \{[\s\S]*?\} // namespace retrom_rgssad)", rgssad_patched)
        self.assertIsNotNone(rg_match)
        rg_harness = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

typedef int64_t PHYSFS_sint64;
typedef uint64_t PHYSFS_uint64;
struct PHYSFS_Io {
    const uint8_t *buf;
    int64_t len;
    int64_t pos;
    PHYSFS_sint64 (*read)(PHYSFS_Io *io, void *dst, PHYSFS_uint64 n);
    int (*seek)(PHYSFS_Io *io, PHYSFS_uint64 off);
    PHYSFS_sint64 (*tell)(PHYSFS_Io *io);
    PHYSFS_sint64 (*length)(PHYSFS_Io *io);
};
static PHYSFS_sint64 mem_read(PHYSFS_Io *io, void *dst, PHYSFS_uint64 n) {
    int64_t avail = io->len - io->pos;
    if (avail <= 0) return 0;
    if ((int64_t)n > avail) n = (PHYSFS_uint64)avail;
    std::memcpy(dst, io->buf + io->pos, n);
    io->pos += (int64_t)n;
    return (PHYSFS_sint64)n;
}
static int mem_seek(PHYSFS_Io *io, PHYSFS_uint64 off) {
    if ((int64_t)off > io->len) return 0;
    io->pos = (int64_t)off;
    return 1;
}
static PHYSFS_sint64 mem_tell(PHYSFS_Io *io) { return io->pos; }
static PHYSFS_sint64 mem_length(PHYSFS_Io *io) { return io->len; }
#define IO_READ(io, dest, size) ((io)->read((io), (dest), (size)) == (PHYSFS_sint64)(size))
static bool readUint32(PHYSFS_Io *io, uint32_t &result) {
    uint8_t b[4];
    if (io->read(io, b, 4) != 4) return false;
    result = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
    return true;
}
static inline uint32_t advanceMagic(uint32_t &magic) { uint32_t old = magic; magic = magic * 7 + 3; return old; }
template <typename K, typename V> struct BoostHash : std::map<K, V> { void insert(const K &k, const V &v) { (*this)[k] = v; } };
template <typename K> using BoostSet = std::set<K>;
struct RGSS_entryData { int64_t offset; uint64_t size; uint32_t startMagic; };
struct RGSS_archiveData { BoostHash<std::string, RGSS_entryData> entryHash; BoostHash<std::string, BoostSet<std::string>> dirHash; };
static void processDirectories(RGSS_archiveData *, BoostSet<std::string> &, char *, uint32_t) {}
''' + rg_match.group(1) + r'''
static std::vector<uint8_t> build_archive(uint32_t init_magic, const std::vector<std::pair<std::string, std::string>> &files) {
    std::vector<uint8_t> out = {'R','G','S','S','A','D',0,1};
    uint32_t m = init_magic;
    auto push_u32 = [&](uint32_t v) {
        out.push_back(v & 0xff); out.push_back((v >> 8) & 0xff);
        out.push_back((v >> 16) & 0xff); out.push_back((v >> 24) & 0xff);
    };
    for (const auto &kv : files) {
        push_u32((uint32_t)kv.first.size() ^ advanceMagic(m));
        for (char c : kv.first) out.push_back((uint8_t)((uint8_t)c ^ (advanceMagic(m) & 0xff)));
        push_u32((uint32_t)kv.second.size() ^ advanceMagic(m));
        uint32_t fm = m;
        for (size_t i = 0; i < kv.second.size(); ++i) {
            uint8_t kbyte = (uint8_t)((fm >> ((i % 4) * 8)) & 0xff);
            out.push_back((uint8_t)kv.second[i] ^ kbyte);
            if ((i % 4) == 3) advanceMagic(fm);
        }
    }
    return out;
}
int main() {
    auto custom = build_archive(0x8640060cu, {{"Data\\Actors.rxdata", "hello"}, {"Graphics\\Titles\\001.png", "world123"}});
    PHYSFS_Io io{custom.data(), (int64_t)custom.size(), 0, mem_read, mem_seek, mem_tell, mem_length};
    retrom_rgssad::BufferedIo bio(&io, io.len);
    RGSS_archiveData data;
    assert(!retrom_rgssad::tryParseV1(bio, 0xDEADCAFEu, &data));
    uint32_t rec = 0;
    assert(retrom_rgssad::recoverAndParseV1(bio, &data, rec));
    assert(rec == 0x8640060cu);
    assert(data.entryHash.count("Data/Actors.rxdata") == 1 && data.entryHash["Data/Actors.rxdata"].size == 5);
    assert(data.entryHash.count("Graphics/Titles/001.png") == 1 && data.entryHash["Graphics/Titles/001.png"].size == 8);
    // Standard key still works directly in a single pass
    auto std_arch = build_archive(0xDEADCAFEu, {{"Data\\Scripts.rxdata", "abc"}});
    PHYSFS_Io io2{std_arch.data(), (int64_t)std_arch.size(), 0, mem_read, mem_seek, mem_tell, mem_length};
    retrom_rgssad::BufferedIo bio2(&io2, io2.len);
    RGSS_archiveData data2;
    assert(retrom_rgssad::tryParseV1(bio2, 0xDEADCAFEu, &data2));
    assert(data2.entryHash.count("Data/Scripts.rxdata") == 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "rgssad_check.cpp"
            exe = Path(temporary) / "rgssad_check"
            cpp.write_text(rg_harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_ruby18_top_self_string_aset_and_magic_coding(self) -> None:
        patch = module()
        patched = patch.patch_binding((ROOT / "mkxp-z/binding-sandbox/binding-sandbox.cpp").read_text(encoding="utf-8"))
        self.assertNotIn("top_self = SANDBOX_NIL;", patched)
        self.assertIn('SANDBOX_AWAIT_R(top_self, rb_eval_string, "self");', patched)
        self.assertIn("retrom_strip_ruby18_magic_coding", patched)
        self.assertIn("_retrom_orig_aset", patched)

        # Verify C++ retrom_strip_ruby18_magic_coding behavior
        helper_start = patched.index("static void retrom_strip_ruby18_magic_coding")
        helper_end = patched.index("void sandbox_binding_init::operator()()", helper_start)
        helper_cpp = patched[helper_start:helper_end]
        cpp_harness = (
            "#include <cassert>\n#include <cstring>\n#include <string>\n"
            + helper_cpp
            + r'''
int main() {
    auto run = [](std::string s) {
        retrom_strip_ruby18_magic_coding(s.data());
        return s;
    };
    assert(run("# coding: utf-8\nx = 1\n") == "# _oding: utf-8\nx = 1\n");
    assert(run("# -*- encoding: utf-8 -*-\n") == "# -*- en_oding: utf-8 -*-\n");
    assert(run("#!/usr/bin/ruby\n# coding = utf-8\n") == "#!/usr/bin/ruby\n# _oding = utf-8\n");
    assert(run("\xEF\xBB\xBF# coding: utf-8\n") == "\xEF\xBB\xBF# _oding: utf-8\n");
    assert(run("# normal comment\n# coding: utf-8\n") == "# normal comment\n# coding: utf-8\n");
    return 0;
}
'''
        )
        with tempfile.TemporaryDirectory() as temporary:
            cpp = Path(temporary) / "coding_check.cpp"
            exe = Path(temporary) / "coding_check"
            cpp.write_text(cpp_harness, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O2", str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

        # Verify Ruby 1.8 String#[]= integer byte assignment semantics
        ruby_test = r'''
class String
  unless method_defined?(:_retrom_orig_aset)
    alias_method :_retrom_orig_aset, :[]=
    def []=(*args)
      if args.length == 2 && args[0].is_a?(Integer) && args[1].is_a?(Integer)
        idx = args[0]
        val = args[1] & 0xff
        if idx == bytesize
          self << val
        else
          setbyte(idx, val)
        end
        return args[1]
      elsif args.length >= 2 && args[-1].is_a?(Integer)
        val = args[-1]
        b = val & 0xff
        ch = (encoding == Encoding::ASCII_8BIT || b >= 128) ? b.chr(Encoding::ASCII_8BIT) : b.chr(encoding)
        args[-1] = ch
        _retrom_orig_aset(*args)
        return val
      end
      _retrom_orig_aset(*args)
    end
  end
end
s = "\x00".b * 32
raise unless (s[26] = 0xfa) == 0xfa && s.getbyte(26) == 0xfa
s[-1] = 0x05
raise unless s.getbyte(31) == 0x05
s[32] = 0x41
raise unless s.bytesize == 33 && s.getbyte(32) == 0x41
s[0, 2] = 0x42
raise unless s.getbyte(0) == 0x42 && s.bytesize == 32
s[0] = "XY"
raise unless s.byteslice(0, 2) == "XY"
'''
        subprocess.run(["ruby", "-e", ruby_test], check=True)

        # Verify Kernel32::RtlZeroMemory is wired in win32_wrap.rb
        wrapped = patch.patch_win32_wrap((ROOT / "mkxp-z/scripts/preload/win32_wrap.rb").read_text(encoding="utf-8"))
        self.assertIn("class RtlZeroMemory", wrapped)


if __name__ == "__main__":
    unittest.main()

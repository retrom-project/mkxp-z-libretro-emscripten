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

          # Path-prefixed DLLs (e.g. System/WFExit, Lib/BackgroundRunning) must not raise NameError.
          wfexit = Win32API.new('System/WFExit', 'hookExit', 'v', 'l')
          raise 'wfexit call' unless wfexit.call == 0
          bg = Win32API.new('Lib\\BackgroundRunning.dll', 'Start', 'v', 'l')
          raise 'bg call' unless bg.call == 0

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
        for invalid in (
            fs_src.replace(patch.FS_DIR_CACHE_OLD, ""),
            fs_src.replace(patch.FS_WRITE_PARENT_OLD, ""),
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
        for invalid in (rgssad_src.replace(patch.RGSS3_OLD, ""), rgssad_patched):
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


if __name__ == "__main__":
    unittest.main()

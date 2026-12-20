"""Restore legacy Ruby RGSS compatibility APIs, frozen Win32API tolerance, native Rijndael/hash/bitmap DLLs, custom-key RGSSAD, and root font loading."""

import argparse
from pathlib import Path
import zipfile


ANCHOR = '        SANDBOX_AWAIT(rb_define_method, sb()->rb_mKernel(), "type", (VALUE (*)(ANYARGS))legacy_kernel_type, 0);\n'
COMPATIBILITY = '''
        // Ruby 3.2 removed legacy taint APIs and Fixnum/Bignum aliases used by
        // older RGSS scripts. Preserve Ruby 2.7-3.1 semantics inside the sandbox.
        SANDBOX_AWAIT(rb_eval_string, R"ruby(
Fixnum = Integer unless defined?(Fixnum)
Bignum = Integer unless defined?(Bignum)
class Object
  def taint; self; end
  alias untaint taint
  alias trust taint
  alias untrust taint
  def tainted?; false; end
  alias untrusted? tainted?
end
)ruby");
'''

PRELOAD_LOOP_ANCHOR = (
    '        // Execute preload scripts\n'
    '        for (SANDBOX_SLOT(3) = 0; SANDBOX_SLOT(3) < shState->config().preloadScripts.size(); ++SANDBOX_SLOT(3)) {\n'
    '            SANDBOX_AWAIT_S(9, run_custom_script, shState->config().preloadScripts[SANDBOX_SLOT(3)].c_str());\n'
    '            if (SANDBOX_SLOT(9) != SANDBOX_UNDEF) {\n'
    '                return;\n'
    '            }\n'
    '        }\n'
)
RGSS12_HIDE_BASICOBJECT = '''
        // RGSS1/RGSS2 ran on Ruby 1.8 where BasicObject did not exist (scripts
        // like WF-RGSS use `defined?(BasicObject)` to detect RGSS3) and where
        // `String#[]=` accepted Integer byte values (matching 0022-string-aref).
        if (shState->config().rgssVersion < 3) {
            SANDBOX_AWAIT(rb_eval_string, R"ruby(
if Object.const_defined?(:BasicObject, false) || Object.superclass.const_defined?(:BasicObject, false)
  __retrom_bo = Object.superclass
  Object.send(:remove_const, :BasicObject) if Object.const_defined?(:BasicObject, false)
  __retrom_bo.send(:remove_const, :BasicObject) if __retrom_bo && __retrom_bo.const_defined?(:BasicObject, false)
end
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
)ruby");
        }
'''

TOP_SELF_OLD = (
    '        if (rgssVer == 1) {\n'
    '            top_self = SANDBOX_NIL;\n'
    '        } else {\n'
    '            SANDBOX_AWAIT_R(top_self, rb_eval_string, "self");\n'
    '        }\n'
)
TOP_SELF_NEW = (
    '        // Ruby 1.8 allowed @ivar writes on nil, whereas Ruby 3.2+ freezes nil.\n'
    '        // Always use the unfrozen top-level main object for all RGSS versions.\n'
    '        SANDBOX_AWAIT_R(top_self, rb_eval_string, "self");\n'
)

SCRIPT_DECODE_OLD = (
    '            SANDBOX_AWAIT_S(0, mkxp_str_new_cstr, (const char *)sb().script_decode_buffer.data());\n'
)
SCRIPT_DECODE_NEW = (
    '            if (sb().using_ruby18_encoding()) {\n'
    '                retrom_strip_ruby18_magic_coding((char *)sb().script_decode_buffer.data());\n'
    '            }\n'
    '            SANDBOX_AWAIT_S(0, mkxp_str_new_cstr, (const char *)sb().script_decode_buffer.data());\n'
)

RUBY18_MAGIC_CODING_HELPER = r'''static void retrom_strip_ruby18_magic_coding(char *buf) noexcept {
    if (!buf) return;
    char *p = buf;
    if ((unsigned char)p[0] == 0xEF && (unsigned char)p[1] == 0xBB && (unsigned char)p[2] == 0xBF) {
        p += 3;
    }
    for (int line = 0; line < 2 && *p; ++line) {
        char *ls = p;
        char *le = ls;
        while (*le && *le != '\n' && *le != '\r') ++le;
        char *s = ls;
        while (s < le && (*s == ' ' || *s == '\t')) ++s;
        if (line == 0 && s + 1 < le && s[0] == '#' && s[1] == '!') {
            p = le;
            if (*p == '\r') ++p;
            if (*p == '\n') ++p;
            continue;
        }
        if (s < le && *s == '#') {
            for (char *q = s + 1; q + 6 < le; ++q) {
                char c0 = q[0] | 0x20, c1 = q[1] | 0x20, c2 = q[2] | 0x20;
                char c3 = q[3] | 0x20, c4 = q[4] | 0x20, c5 = q[5] | 0x20;
                if (c0 == 'c' && c1 == 'o' && c2 == 'd' && c3 == 'i' && c4 == 'n' && c5 == 'g') {
                    char *after = q + 6;
                    while (after < le && (*after == ' ' || *after == '\t')) ++after;
                    if (after < le && (*after == ':' || *after == '=')) {
                        q[0] = '_';
                    }
                }
            }
        }
        break;
    }
}
'''

BINDING_INC_ANCHOR = '#include "bitmap-binding.h"\n'
BINDING_INC_EXTRA = '#include "bitmap.h"\n#include <algorithm>\n#include <vector>\n'

WIN32_CLASS_ANCHOR = '        SANDBOX_AWAIT(rb_define_alias, win32api_class, "Call", "call");\n'
WIN32_CLASS_EXTRA = (
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_rijndael_cbc", '
    '(VALUE (*)(ANYARGS))win32api_rijndael_cbc, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_hash", '
    '(VALUE (*)(ANYARGS))win32api_hash, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_blend_blt", '
    '(VALUE (*)(ANYARGS))win32api_tktk_blend_blt, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_blur", '
    '(VALUE (*)(ANYARGS))win32api_tktk_blur, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_change_tone", '
    '(VALUE (*)(ANYARGS))win32api_tktk_change_tone, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_clip_mask", '
    '(VALUE (*)(ANYARGS))win32api_tktk_clip_mask, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_mosaic", '
    '(VALUE (*)(ANYARGS))win32api_tktk_mosaic, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_get_pixels", '
    '(VALUE (*)(ANYARGS))win32api_tktk_get_pixels, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_set_pixels", '
    '(VALUE (*)(ANYARGS))win32api_tktk_set_pixels, -1);\n'
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_tktk_encode_png", '
    '(VALUE (*)(ANYARGS))win32api_tktk_encode_png, -1);\n'
)

WIN32_CALL_ANCHOR = "void sandbox_binding_init::operator()() {\n"
RIJNDAEL_CPP = r'''namespace retrom_rijndael {
static constexpr uint8_t kSbox[256] = {
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
};
static constexpr uint8_t kInvSbox[256] = {
    0x52,0x09,0x6a,0xd5,0x30,0x36,0xa5,0x38,0xbf,0x40,0xa3,0x9e,0x81,0xf3,0xd7,0xfb,
    0x7c,0xe3,0x39,0x82,0x9b,0x2f,0xff,0x87,0x34,0x8e,0x43,0x44,0xc4,0xde,0xe9,0xcb,
    0x54,0x7b,0x94,0x32,0xa6,0xc2,0x23,0x3d,0xee,0x4c,0x95,0x0b,0x42,0xfa,0xc3,0x4e,
    0x08,0x2e,0xa1,0x66,0x28,0xd9,0x24,0xb2,0x76,0x5b,0xa2,0x49,0x6d,0x8b,0xd1,0x25,
    0x72,0xf8,0xf6,0x64,0x86,0x68,0x98,0x16,0xd4,0xa4,0x5c,0xcc,0x5d,0x65,0xb6,0x92,
    0x6c,0x70,0x48,0x50,0xfd,0xed,0xb9,0xda,0x5e,0x15,0x46,0x57,0xa7,0x8d,0x9d,0x84,
    0x90,0xd8,0xab,0x00,0x8c,0xbc,0xd3,0x0a,0xf7,0xe4,0x58,0x05,0xb8,0xb3,0x45,0x06,
    0xd0,0x2c,0x1e,0x8f,0xca,0x3f,0x0f,0x02,0xc1,0xaf,0xbd,0x03,0x01,0x13,0x8a,0x6b,
    0x3a,0x91,0x11,0x41,0x4f,0x67,0xdc,0xea,0x97,0xf2,0xcf,0xce,0xf0,0xb4,0xe6,0x73,
    0x96,0xac,0x74,0x22,0xe7,0xad,0x35,0x85,0xe2,0xf9,0x37,0xe8,0x1c,0x75,0xdf,0x6e,
    0x47,0xf1,0x1a,0x71,0x1d,0x29,0xc5,0x89,0x6f,0xb7,0x62,0x0e,0xaa,0x18,0xbe,0x1b,
    0xfc,0x56,0x3e,0x4b,0xc6,0xd2,0x79,0x20,0x9a,0xdb,0xc0,0xfe,0x78,0xcd,0x5a,0xf4,
    0x1f,0xdd,0xa8,0x33,0x88,0x07,0xc7,0x31,0xb1,0x12,0x10,0x59,0x27,0x80,0xec,0x5f,
    0x60,0x51,0x7f,0xa9,0x19,0xb5,0x4a,0x0d,0x2d,0xe5,0x7a,0x9f,0x93,0xc9,0x9c,0xef,
    0xa0,0xe0,0x3b,0x4d,0xae,0x2a,0xf5,0xb0,0xc8,0xeb,0xbb,0x3c,0x83,0x53,0x99,0x61,
    0x17,0x2b,0x04,0x7e,0xba,0x77,0xd6,0x26,0xe1,0x69,0x14,0x63,0x55,0x21,0x0c,0x7d,
};
static inline uint8_t xtime(uint8_t x) noexcept {
    return (uint8_t)((x << 1) ^ ((x & 0x80) ? 0x1b : 0x00));
}
static inline uint8_t gmul(uint8_t a, uint8_t b) noexcept {
    uint8_t p = 0;
    for (int i = 0; i < 8; ++i) {
        if (b & 1) p ^= a;
        a = xtime(a);
        b >>= 1;
    }
    return p;
}
static inline void expand_key(const uint8_t *key, int nb, int nk, int nr, uint8_t *w) noexcept {
    const int totalWords = nb * (nr + 1);
    std::memcpy(w, key, (size_t)nk * 4);
    uint8_t rcon = 1;
    for (int i = nk; i < totalWords; ++i) {
        uint8_t t0 = w[(i - 1) * 4 + 0];
        uint8_t t1 = w[(i - 1) * 4 + 1];
        uint8_t t2 = w[(i - 1) * 4 + 2];
        uint8_t t3 = w[(i - 1) * 4 + 3];
        if (i % nk == 0) {
            uint8_t u0 = (uint8_t)(kSbox[t1] ^ rcon);
            uint8_t u1 = kSbox[t2];
            uint8_t u2 = kSbox[t3];
            uint8_t u3 = kSbox[t0];
            t0 = u0; t1 = u1; t2 = u2; t3 = u3;
            rcon = xtime(rcon);
        } else if (nk > 6 && (i % nk == 4)) {
            t0 = kSbox[t0]; t1 = kSbox[t1]; t2 = kSbox[t2]; t3 = kSbox[t3];
        }
        w[i * 4 + 0] = (uint8_t)(w[(i - nk) * 4 + 0] ^ t0);
        w[i * 4 + 1] = (uint8_t)(w[(i - nk) * 4 + 1] ^ t1);
        w[i * 4 + 2] = (uint8_t)(w[(i - nk) * 4 + 2] ^ t2);
        w[i * 4 + 3] = (uint8_t)(w[(i - nk) * 4 + 3] ^ t3);
    }
}
static inline void shift_offsets(int nb, int (&sh)[4]) noexcept {
    sh[0] = 0; sh[1] = 1;
    sh[2] = (nb == 8) ? 3 : 2;
    sh[3] = (nb == 8) ? 4 : 3;
}
static void encrypt_block(uint8_t *s, const uint8_t *w, int nb, int nr) noexcept {
    const int bs = nb * 4;
    int sh[4]; shift_offsets(nb, sh);
    uint8_t tmp[32];
    for (int i = 0; i < bs; ++i) s[i] ^= w[i];
    for (int r = 1; r <= nr; ++r) {
        for (int row = 0; row < 4; ++row) {
            for (int col = 0; col < nb; ++col) {
                tmp[col * 4 + row] = kSbox[s[((col + sh[row]) % nb) * 4 + row]];
            }
        }
        const uint8_t *rk = w + r * bs;
        if (r < nr) {
            for (int col = 0; col < nb; ++col) {
                const int idx = col * 4;
                const uint8_t a0 = tmp[idx], a1 = tmp[idx + 1], a2 = tmp[idx + 2], a3 = tmp[idx + 3];
                const uint8_t x = (uint8_t)(a0 ^ a1 ^ a2 ^ a3);
                s[idx + 0] = (uint8_t)(a0 ^ x ^ xtime((uint8_t)(a0 ^ a1)) ^ rk[idx + 0]);
                s[idx + 1] = (uint8_t)(a1 ^ x ^ xtime((uint8_t)(a1 ^ a2)) ^ rk[idx + 1]);
                s[idx + 2] = (uint8_t)(a2 ^ x ^ xtime((uint8_t)(a2 ^ a3)) ^ rk[idx + 2]);
                s[idx + 3] = (uint8_t)(a3 ^ x ^ xtime((uint8_t)(a3 ^ a0)) ^ rk[idx + 3]);
            }
        } else {
            for (int i = 0; i < bs; ++i) s[i] = (uint8_t)(tmp[i] ^ rk[i]);
        }
    }
}
static void decrypt_block(uint8_t *s, const uint8_t *w, int nb, int nr) noexcept {
    const int bs = nb * 4;
    int sh[4]; shift_offsets(nb, sh);
    uint8_t tmp[32];
    const uint8_t *rk = w + nr * bs;
    for (int i = 0; i < bs; ++i) s[i] ^= rk[i];
    for (int r = nr - 1; r >= 0; --r) {
        for (int row = 0; row < 4; ++row) {
            for (int col = 0; col < nb; ++col) {
                int src = col - sh[row];
                if (src < 0) src += nb;
                tmp[col * 4 + row] = kInvSbox[s[src * 4 + row]];
            }
        }
        rk = w + r * bs;
        for (int i = 0; i < bs; ++i) tmp[i] ^= rk[i];
        if (r > 0) {
            for (int col = 0; col < nb; ++col) {
                const int idx = col * 4;
                const uint8_t a0 = tmp[idx], a1 = tmp[idx + 1], a2 = tmp[idx + 2], a3 = tmp[idx + 3];
                s[idx + 0] = (uint8_t)(gmul(a0, 14) ^ gmul(a1, 11) ^ gmul(a2, 13) ^ gmul(a3, 9));
                s[idx + 1] = (uint8_t)(gmul(a0, 9)  ^ gmul(a1, 14) ^ gmul(a2, 11) ^ gmul(a3, 13));
                s[idx + 2] = (uint8_t)(gmul(a0, 13) ^ gmul(a1, 9)  ^ gmul(a2, 14) ^ gmul(a3, 11));
                s[idx + 3] = (uint8_t)(gmul(a0, 11) ^ gmul(a1, 13) ^ gmul(a2, 9)  ^ gmul(a3, 14));
            }
        } else {
            std::memcpy(s, tmp, (size_t)bs);
        }
    }
}
static bool cbc_transform(bool encrypt, uint8_t *data, size_t len, int nb, int nk,
                          const uint8_t *iv, const uint8_t *key) noexcept {
    if ((nb != 4 && nb != 6 && nb != 8) || (nk != 4 && nk != 6 && nk != 8)) return false;
    const size_t bs = (size_t)nb * 4;
    if (len % bs != 0) return false;
    if (len == 0) return true;
    if (!data || !iv || !key) return false;
    const int nr = (nb > nk ? nb : nk) + 6;
    uint8_t w[15 * 32];
    expand_key(key, nb, nk, nr, w);
    uint8_t prev[32], saved[32];
    std::memcpy(prev, iv, bs);
    for (size_t off = 0; off < len; off += bs) {
        uint8_t *blk = data + off;
        if (encrypt) {
            for (size_t i = 0; i < bs; ++i) blk[i] ^= prev[i];
            encrypt_block(blk, w, nb, nr);
            std::memcpy(prev, blk, bs);
        } else {
            std::memcpy(saved, blk, bs);
            decrypt_block(blk, w, nb, nr);
            for (size_t i = 0; i < bs; ++i) blk[i] ^= prev[i];
            std::memcpy(prev, saved, bs);
        }
    }
    return true;
}
} // namespace retrom_rijndael

static VALUE win32api_rijndael_cbc(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, VALUE, wasm_ptr_t, wasm_ptr_t, wasm_ptr_t,
                           wasm_size_t, wasm_size_t, wasm_size_t, int32_t, int32_t, int32_t> slots;

        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 7, 7);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 1);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 4);
                SANDBOX_SLOT(2) = sb()->ref<VALUE>(argv, 5);
                SANDBOX_AWAIT_S(9, rb_num2int, sb()->ref<VALUE>(argv, 2));
                SANDBOX_AWAIT_S(10, rb_num2int, sb()->ref<VALUE>(argv, 3));
                SANDBOX_AWAIT_S(11, rb_num2int, sb()->ref<VALUE>(argv, 6));
                if ((SANDBOX_SLOT(9) != 4 && SANDBOX_SLOT(9) != 6 && SANDBOX_SLOT(9) != 8) ||
                    (SANDBOX_SLOT(10) != 4 && SANDBOX_SLOT(10) != 6 && SANDBOX_SLOT(10) != 8) ||
                    SANDBOX_SLOT(11) < 0 || (SANDBOX_SLOT(11) % (SANDBOX_SLOT(9) * 4)) != 0) {
                    return SANDBOX_FALSE;
                }
                SANDBOX_AWAIT_S(3, rb_string_value_ptr, &SANDBOX_SLOT(0));
                SANDBOX_AWAIT(rb_str_modify, SANDBOX_SLOT(0));
                SANDBOX_AWAIT_S(3, rb_string_value_ptr, &SANDBOX_SLOT(0));
                SANDBOX_AWAIT_S(6, get_bytesize, SANDBOX_SLOT(0));
                SANDBOX_AWAIT_S(4, rb_string_value_ptr, &SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(7, get_bytesize, SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(5, rb_string_value_ptr, &SANDBOX_SLOT(2));
                SANDBOX_AWAIT_S(8, get_bytesize, SANDBOX_SLOT(2));
                if (SANDBOX_SLOT(6) < (wasm_size_t)SANDBOX_SLOT(11) ||
                    SANDBOX_SLOT(7) < (wasm_size_t)(SANDBOX_SLOT(9) * 4) ||
                    SANDBOX_SLOT(8) < (wasm_size_t)(SANDBOX_SLOT(10) * 4)) {
                    return SANDBOX_FALSE;
                }
                if (SANDBOX_SLOT(11) == 0) {
                    return SANDBOX_TRUE;
                }
                sb()->check_bounds(SANDBOX_SLOT(3), (wasm_size_t)SANDBOX_SLOT(11));
                sb()->check_bounds(SANDBOX_SLOT(4), (wasm_size_t)(SANDBOX_SLOT(9) * 4));
                sb()->check_bounds(SANDBOX_SLOT(5), (wasm_size_t)(SANDBOX_SLOT(10) * 4));
                return SANDBOX_BOOL_TO_VALUE(retrom_rijndael::cbc_transform(
                    SANDBOX_VALUE_TO_BOOL(sb()->ref<VALUE>(argv, 0)),
                    &sb()->ref<uint8_t>(SANDBOX_SLOT(3)),
                    (size_t)SANDBOX_SLOT(11),
                    SANDBOX_SLOT(9),
                    SANDBOX_SLOT(10),
                    &sb()->ref<uint8_t>(SANDBOX_SLOT(4)),
                    &sb()->ref<uint8_t>(SANDBOX_SLOT(5))
                ));
            }
            return SANDBOX_FALSE;
        }
    };

    return sb()->bind<struct coro>()()(argc, argv, self);
}

namespace retrom_hash {
static inline uint32_t rotl32(uint32_t x, unsigned n) noexcept {
    return (x << n) | (x >> (32 - n));
}
static inline uint64_t rotr64(uint64_t x, unsigned n) noexcept {
    return (x >> n) | (x << (64 - n));
}

static void md5(const uint8_t *data, size_t len, uint8_t out[16]) noexcept {
    static constexpr uint32_t kK[64] = {
        0xd76aa478,0xe8c7b756,0x242070db,0xc1bdceee,0xf57c0faf,0x4787c62a,0xa8304613,0xfd469501,
        0x698098d8,0x8b44f7af,0xffff5bb1,0x895cd7be,0x6b901122,0xfd987193,0xa679438e,0x49b40821,
        0xf61e2562,0xc040b340,0x265e5a51,0xe9b6c7aa,0xd62f105d,0x02441453,0xd8a1e681,0xe7d3fbc8,
        0x21e1cde6,0xc33707d6,0xf4d50d87,0x455a14ed,0xa9e3e905,0xfcefa3f8,0x676f02d9,0x8d2a4c8a,
        0xfffa3942,0x8771f681,0x6d9d6122,0xfde5380c,0xa4beea44,0x4bdecfa9,0xf6bb4b60,0xbebfbc70,
        0x289b7ec6,0xeaa127fa,0xd4ef3085,0x04881d05,0xd9d4d039,0xe6db99e5,0x1fa27cf8,0xc4ac5665,
        0xf4292244,0x432aff97,0xab9423a7,0xfc93a039,0x655b59c3,0x8f0ccc92,0xffeff47d,0x85845dd1,
        0x6fa87e4f,0xfe2ce6e0,0xa3014314,0x4e0811a1,0xf7537e82,0xbd3af235,0x2ad7d2bb,0xeb86d391,
    };
    static constexpr uint8_t kS[64] = {
        7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,
        5, 9,14,20,5, 9,14,20,5, 9,14,20,5, 9,14,20,
        4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,
        6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21,
    };
    uint32_t a0 = 0x67452301u, b0 = 0xefcdab89u, c0 = 0x98badcfeu, d0 = 0x10325476u;
    auto process_block = [&](const uint8_t blk[64]) {
        uint32_t m[16];
        for (int i = 0; i < 16; ++i) {
            m[i] = (uint32_t)blk[i * 4] | ((uint32_t)blk[i * 4 + 1] << 8) |
                   ((uint32_t)blk[i * 4 + 2] << 16) | ((uint32_t)blk[i * 4 + 3] << 24);
        }
        uint32_t a = a0, b = b0, c = c0, d = d0;
        for (int i = 0; i < 64; ++i) {
            uint32_t f, g;
            if (i < 16) { f = (b & c) | ((~b) & d); g = (uint32_t)i; }
            else if (i < 32) { f = (d & b) | ((~d) & c); g = (uint32_t)((5 * i + 1) & 15); }
            else if (i < 48) { f = b ^ c ^ d; g = (uint32_t)((3 * i + 5) & 15); }
            else { f = c ^ (b | (~d)); g = (uint32_t)((7 * i) & 15); }
            uint32_t tmp = d;
            d = c; c = b;
            b = b + rotl32(a + f + kK[i] + m[g], kS[i]);
            a = tmp;
        }
        a0 += a; b0 += b; c0 += c; d0 += d;
    };
    size_t off = 0;
    while (off + 64 <= len) { process_block(data + off); off += 64; }
    uint8_t tail[128] = {};
    size_t rem = len - off;
    if (rem > 0) std::memcpy(tail, data + off, rem);
    tail[rem] = 0x80;
    size_t pad_blocks = (rem < 56) ? 1 : 2;
    uint64_t bit_len = (uint64_t)len * 8u;
    for (int i = 0; i < 8; ++i) tail[pad_blocks * 64 - 8 + i] = (uint8_t)((bit_len >> (i * 8)) & 0xffu);
    process_block(tail);
    if (pad_blocks == 2) process_block(tail + 64);
    uint32_t h[4] = {a0, b0, c0, d0};
    for (int i = 0; i < 4; ++i) {
        out[i * 4 + 0] = (uint8_t)(h[i] & 0xffu);
        out[i * 4 + 1] = (uint8_t)((h[i] >> 8) & 0xffu);
        out[i * 4 + 2] = (uint8_t)((h[i] >> 16) & 0xffu);
        out[i * 4 + 3] = (uint8_t)((h[i] >> 24) & 0xffu);
    }
}

static void sha1(const uint8_t *data, size_t len, uint8_t out[20]) noexcept {
    uint32_t h0 = 0x67452301u, h1 = 0xefcdab89u, h2 = 0x98badcfeu, h3 = 0x10325476u, h4 = 0xc3d2e1f0u;
    auto process_block = [&](const uint8_t blk[64]) {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            w[i] = ((uint32_t)blk[i * 4] << 24) | ((uint32_t)blk[i * 4 + 1] << 16) |
                   ((uint32_t)blk[i * 4 + 2] << 8) | (uint32_t)blk[i * 4 + 3];
        }
        for (int i = 16; i < 80; ++i) w[i] = rotl32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        uint32_t a = h0, b = h1, c = h2, d = h3, e = h4;
        for (int i = 0; i < 80; ++i) {
            uint32_t f, k;
            if (i < 20) { f = (b & c) | ((~b) & d); k = 0x5a827999u; }
            else if (i < 40) { f = b ^ c ^ d; k = 0x6ed9eba1u; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdcu; }
            else { f = b ^ c ^ d; k = 0xca62c1d6u; }
            uint32_t tmp = rotl32(a, 5) + f + e + k + w[i];
            e = d; d = c; c = rotl32(b, 30); b = a; a = tmp;
        }
        h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
    };
    size_t off = 0;
    while (off + 64 <= len) { process_block(data + off); off += 64; }
    uint8_t tail[128] = {};
    size_t rem = len - off;
    if (rem > 0) std::memcpy(tail, data + off, rem);
    tail[rem] = 0x80;
    size_t pad_blocks = (rem < 56) ? 1 : 2;
    uint64_t bit_len = (uint64_t)len * 8u;
    for (int i = 0; i < 8; ++i) tail[pad_blocks * 64 - 8 + i] = (uint8_t)((bit_len >> (56 - i * 8)) & 0xffu);
    process_block(tail);
    if (pad_blocks == 2) process_block(tail + 64);
    uint32_t h[5] = {h0, h1, h2, h3, h4};
    for (int i = 0; i < 5; ++i) {
        out[i * 4 + 0] = (uint8_t)((h[i] >> 24) & 0xffu);
        out[i * 4 + 1] = (uint8_t)((h[i] >> 16) & 0xffu);
        out[i * 4 + 2] = (uint8_t)((h[i] >> 8) & 0xffu);
        out[i * 4 + 3] = (uint8_t)(h[i] & 0xffu);
    }
}

static void sha512(const uint8_t *data, size_t len, uint8_t out[64]) noexcept {
    static constexpr uint64_t kK[80] = {
        0x428a2f98d728ae22ULL,0x7137449123ef65cdULL,0xb5c0fbcfec4d3b2fULL,0xe9b5dba58189dbbcULL,
        0x3956c25bf348b538ULL,0x59f111f1b605d019ULL,0x923f82a4af194f9bULL,0xab1c5ed5da6d8118ULL,
        0xd807aa98a3030242ULL,0x12835b0145706fbeULL,0x243185be4ee4b28cULL,0x550c7dc3d5ffb4e2ULL,
        0x72be5d74f27b896fULL,0x80deb1fe3b1696b1ULL,0x9bdc06a725c71235ULL,0xc19bf174cf692694ULL,
        0xe49b69c19ef14ad2ULL,0xefbe4786384f25e3ULL,0x0fc19dc68b8cd5b5ULL,0x240ca1cc77ac9c65ULL,
        0x2de92c6f592b0275ULL,0x4a7484aa6ea6e483ULL,0x5cb0a9dcbd41fbd4ULL,0x76f988da831153b5ULL,
        0x983e5152ee66dfabULL,0xa831c66d2db43210ULL,0xb00327c898fb213fULL,0xbf597fc7beef0ee4ULL,
        0xc6e00bf33da88fc2ULL,0xd5a79147930aa725ULL,0x06ca6351e003826fULL,0x142929670a0e6e70ULL,
        0x27b70a8546d22ffcULL,0x2e1b21385c26c926ULL,0x4d2c6dfc5ac42aedULL,0x53380d139d95b3dfULL,
        0x650a73548baf63deULL,0x766a0abb3c77b2a8ULL,0x81c2c92e47edaee6ULL,0x92722c851482353bULL,
        0xa2bfe8a14cf10364ULL,0xa81a664bbc423001ULL,0xc24b8b70d0f89791ULL,0xc76c51a30654be30ULL,
        0xd192e819d6ef5218ULL,0xd69906245565a910ULL,0xf40e35855771202aULL,0x106aa07032bbd1b8ULL,
        0x19a4c116b8d2d0c8ULL,0x1e376c085141ab53ULL,0x2748774cdf8eeb99ULL,0x34b0bcb5e19b48a8ULL,
        0x391c0cb3c5c95a63ULL,0x4ed8aa4ae3418acbULL,0x5b9cca4f7763e373ULL,0x682e6ff3d6b2b8a3ULL,
        0x748f82ee5defb2fcULL,0x78a5636f43172f60ULL,0x84c87814a1f0ab72ULL,0x8cc702081a6439ecULL,
        0x90befffa23631e28ULL,0xa4506cebde82bde9ULL,0xbef9a3f7b2c67915ULL,0xc67178f2e372532bULL,
        0xca273eceea26619cULL,0xd186b8c721c0c207ULL,0xeada7dd6cde0eb1eULL,0xf57d4f7fee6ed178ULL,
        0x06f067aa72176fbaULL,0x0a637dc5a2c898a6ULL,0x113f9804bef90daeULL,0x1b710b35131c471bULL,
        0x28db77f523047d84ULL,0x32caab7b40c72493ULL,0x3c9ebe0a15c9bebcULL,0x431d67c49c100d4cULL,
        0x4cc5d4becb3e42b6ULL,0x597f299cfc657e2aULL,0x5fcb6fab3ad6faecULL,0x6c44198c4a475817ULL,
    };
    uint64_t h[8] = {
        0x6a09e667f3bcc908ULL,0xbb67ae8584caa73bULL,0x3c6ef372fe94f82bULL,0xa54ff53a5f1d36f1ULL,
        0x510e527fade682d1ULL,0x9b05688c2b3e6c1fULL,0x1f83d9abfb41bd6bULL,0x5be0cd19137e2179ULL,
    };
    auto process_block = [&](const uint8_t blk[128]) {
        uint64_t w[80];
        for (int i = 0; i < 16; ++i) {
            uint64_t v = 0;
            for (int j = 0; j < 8; ++j) v = (v << 8) | blk[i * 8 + j];
            w[i] = v;
        }
        for (int i = 16; i < 80; ++i) {
            uint64_t s0 = rotr64(w[i - 15], 1) ^ rotr64(w[i - 15], 8) ^ (w[i - 15] >> 7);
            uint64_t s1 = rotr64(w[i - 2], 19) ^ rotr64(w[i - 2], 61) ^ (w[i - 2] >> 6);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        uint64_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], k = h[7];
        for (int i = 0; i < 80; ++i) {
            uint64_t s1 = rotr64(e, 14) ^ rotr64(e, 18) ^ rotr64(e, 41);
            uint64_t ch = (e & f) ^ ((~e) & g);
            uint64_t t1 = k + s1 + ch + kK[i] + w[i];
            uint64_t s0 = rotr64(a, 28) ^ rotr64(a, 34) ^ rotr64(a, 39);
            uint64_t maj = (a & b) ^ (a & c) ^ (b & c);
            uint64_t t2 = s0 + maj;
            k = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + t2;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f; h[6] += g; h[7] += k;
    };
    size_t off = 0;
    while (off + 128 <= len) { process_block(data + off); off += 128; }
    uint8_t tail[256] = {};
    size_t rem = len - off;
    if (rem > 0) std::memcpy(tail, data + off, rem);
    tail[rem] = 0x80;
    size_t pad_blocks = (rem < 112) ? 1 : 2;
    uint64_t bit_len_lo = (uint64_t)len * 8u;
    uint64_t bit_len_hi = (uint64_t)len >> 61;
    for (int i = 0; i < 8; ++i) {
        tail[pad_blocks * 128 - 16 + i] = (uint8_t)((bit_len_hi >> (56 - i * 8)) & 0xffu);
        tail[pad_blocks * 128 - 8 + i] = (uint8_t)((bit_len_lo >> (56 - i * 8)) & 0xffu);
    }
    process_block(tail);
    if (pad_blocks == 2) process_block(tail + 128);
    for (int i = 0; i < 8; ++i) {
        for (int j = 0; j < 8; ++j) out[i * 8 + j] = (uint8_t)((h[i] >> (56 - j * 8)) & 0xffu);
    }
}

static bool compute(int algo, const uint8_t *in, size_t in_len, uint8_t *out, size_t out_cap, bool raw) noexcept {
    static constexpr char kHex[] = "0123456789abcdef";
    uint8_t digest[64];
    size_t dlen = 0;
    if (algo == 0) { md5(in, in_len, digest); dlen = 16; }
    else if (algo == 1) { sha1(in, in_len, digest); dlen = 20; }
    else if (algo == 2) { sha512(in, in_len, digest); dlen = 64; }
    else return false;
    if (raw) {
        if (out_cap < dlen) return false;
        std::memcpy(out, digest, dlen);
        return true;
    }
    if (out_cap < dlen * 2) return false;
    for (size_t i = 0; i < dlen; ++i) {
        out[i * 2] = (uint8_t)kHex[(digest[i] >> 4) & 0xf];
        out[i * 2 + 1] = (uint8_t)kHex[digest[i] & 0xf];
    }
    if (out_cap > dlen * 2) out[dlen * 2] = 0;
    return true;
}
} // namespace retrom_hash

namespace retrom_tktk {
static inline uint8_t clamp_u8(int v) noexcept {
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

static void blend_pixel(uint8_t *d, const uint8_t *s, int blend_type, int opacity) noexcept {
    if (blend_type < 0 || blend_type > 7) return;
    if (blend_type == 0) {
        int s_eff = (int)s[3] * opacity;
        if (s_eff < 255) return;
        int sa = s_eff / 255;
        int d_eff = (255 - sa) * (int)d[3];
        if (d_eff == 0) {
            d[0] = s[0]; d[1] = s[1]; d[2] = s[2]; d[3] = (uint8_t)sa;
            return;
        }
        int denom = s_eff + d_eff;
        d[0] = clamp_u8(((int)s[0] * s_eff + (int)d[0] * d_eff) / denom);
        d[1] = clamp_u8(((int)s[1] * s_eff + (int)d[1] * d_eff) / denom);
        d[2] = clamp_u8(((int)s[2] * s_eff + (int)d[2] * d_eff) / denom);
        d[3] = clamp_u8(denom / 255);
        return;
    }
    if (blend_type == 1) {
        int sa = ((int)s[3] * opacity) / 255;
        if (sa == 0) return;
        int da = (int)d[3];
        if (da == sa) {
            d[0] = clamp_u8((int)d[0] + (int)s[0]);
            d[1] = clamp_u8((int)d[1] + (int)s[1]);
            d[2] = clamp_u8((int)d[2] + (int)s[2]);
        } else if (da > sa) {
            d[0] = clamp_u8((int)d[0] + ((int)s[0] * sa) / da);
            d[1] = clamp_u8((int)d[1] + ((int)s[1] * sa) / da);
            d[2] = clamp_u8((int)d[2] + ((int)s[2] * sa) / da);
        } else {
            d[0] = clamp_u8((int)s[0] + ((int)d[0] * da) / sa);
            d[1] = clamp_u8((int)s[1] + ((int)d[1] * da) / sa);
            d[2] = clamp_u8((int)s[2] + ((int)d[2] * da) / sa);
            d[3] = (uint8_t)sa;
        }
        return;
    }
    if (blend_type == 2) {
        int sa = ((int)s[3] * opacity) / 255;
        if (sa == 0) return;
        int da = (int)d[3];
        if (da == sa) {
            d[0] = clamp_u8((int)d[0] - (int)s[0]);
            d[1] = clamp_u8((int)d[1] - (int)s[1]);
            d[2] = clamp_u8((int)d[2] - (int)s[2]);
        } else if (da > sa) {
            d[0] = clamp_u8((int)d[0] - ((int)s[0] * sa) / da);
            d[1] = clamp_u8((int)d[1] - ((int)s[1] * sa) / da);
            d[2] = clamp_u8((int)d[2] - ((int)s[2] * sa) / da);
        } else {
            d[0] = clamp_u8(((int)d[0] * da) / sa - (int)s[0]);
            d[1] = clamp_u8(((int)d[1] * da) / sa - (int)s[1]);
            d[2] = clamp_u8(((int)d[2] * da) / sa - (int)s[2]);
            d[3] = (uint8_t)sa;
        }
        return;
    }
    int dr, dg, db, sr, sg, sb_c;
    if (d[3] == 255) { dr = d[0]; dg = d[1]; db = d[2]; }
    else if (d[3] == 0) { dr = dg = db = 0; }
    else { dr = ((int)d[0] * d[3]) / 255; dg = ((int)d[1] * d[3]) / 255; db = ((int)d[2] * d[3]) / 255; }
    if (s[3] == 255) { sr = s[0]; sg = s[1]; sb_c = s[2]; }
    else if (s[3] == 0) { sr = sg = sb_c = 0; }
    else { sr = ((int)s[0] * s[3]) / 255; sg = ((int)s[1] * s[3]) / 255; sb_c = ((int)s[2] * s[3]) / 255; }
    auto chan = [&](int dc, int sc) -> uint8_t {
        switch (blend_type) {
            case 3: return (uint8_t)((dc * sc) / 255);
            case 4: return sc == 255 ? 255 : clamp_u8((dc * 255) / (255 - sc));
            case 5: return sc == 0 ? 0 : clamp_u8(255 + ((dc - 255) * 255) / sc);
            case 6: return (uint8_t)(255 - ((255 - sc) * (255 - dc)) / 255);
            case 7: return dc < 128 ? (uint8_t)((2 * sc * dc) / 255)
                                    : clamp_u8(2 * (sc + dc - (sc * dc) / 255) - 255);
            default: return (uint8_t)dc;
        }
    };
    d[0] = chan(dr, sr);
    d[1] = chan(dg, sg);
    d[2] = chan(db, sb_c);
    d[3] = 255;
}

static void blend_blt(uint8_t *dst, int dw, int dh, int dx, int dy,
                      const uint8_t *src, int sw, int sh, int rx, int ry, int rw, int rh,
                      int blend_type, int opacity) noexcept {
    if (dw <= 0 || dh <= 0 || sw <= 0 || sh <= 0) return;
    if (dx >= dw || dy >= dh) return;
    if (opacity < 0) opacity = 0;
    if (opacity > 255) opacity = 255;
    if (rx < 0) { rw += rx; dx -= rx; rx = 0; }
    if (ry < 0) { rh += ry; dy -= ry; ry = 0; }
    if (rx + rw > sw) rw = sw - rx;
    if (ry + rh > sh) rh = sh - ry;
    if (dx < 0) { rx -= dx; rw += dx; dx = 0; }
    if (dy < 0) { ry -= dy; rh += dy; dy = 0; }
    if (dx + rw > dw) rw = dw - dx;
    if (dy + rh > dh) rh = dh - dy;
    if (rw <= 0 || rh <= 0) return;
    for (int y = 0; y < rh; ++y) {
        uint8_t *drow = dst + ((size_t)(dy + y) * (size_t)dw + (size_t)dx) * 4;
        const uint8_t *srow = src + ((size_t)(ry + y) * (size_t)sw + (size_t)rx) * 4;
        for (int x = 0; x < rw; ++x) {
            blend_pixel(drow + (size_t)x * 4, srow + (size_t)x * 4, blend_type, opacity);
        }
    }
}

static void change_tone(uint8_t *px, int w, int h, int red, int green, int blue, int simplify) noexcept {
    red = std::max(-256, std::min(256, red));
    green = std::max(-256, std::min(256, green));
    blue = std::max(-256, std::min(256, blue));
    const size_t n = (size_t)w * (size_t)h;
    auto adj = [](uint8_t c, int d) -> uint8_t {
        if (d > 0) return (uint8_t)(c + (((255 - (int)c) * d) >> 8));
        if (d < 0) return (uint8_t)(((int)c * (d + 256)) >> 8);
        return c;
    };
    for (size_t i = 0; i < n; ++i) {
        uint8_t *p = px + i * 4;
        if (simplify && p[3] == 0) continue;
        p[0] = adj(p[0], red);
        p[1] = adj(p[1], green);
        p[2] = adj(p[2], blue);
    }
}

static void clip_mask(uint8_t *dst, int dw, int dh, const uint8_t *mask, int mw, int mh,
                      int x, int y, int outer) noexcept {
    int out_a = std::max(0, std::min(255, outer));
    for (int py = 0; py < dh; ++py) {
        int my = py - y;
        bool y_in = (my >= 0 && my < mh);
        for (int px = 0; px < dw; ++px) {
            int mx = px - x;
            int ma = (y_in && mx >= 0 && mx < mw)
                ? (int)mask[((size_t)my * (size_t)mw + (size_t)mx) * 4 + 3]
                : out_a;
            uint8_t &da = dst[((size_t)py * (size_t)dw + (size_t)px) * 4 + 3];
            da = (uint8_t)(((int)da * ma) / 255);
        }
    }
}

static void mosaic(uint8_t *px, int w, int h, int rx, int ry, int rw, int rh, int msw, int msh) noexcept {
    if (w <= 0 || h <= 0 || msw <= 1 && msh <= 1) return;
    if (msw < 1) msw = 1;
    if (msh < 1) msh = 1;
    int x0 = std::max(0, rx), y0 = std::max(0, ry);
    int x1 = std::min(w, rx + rw), y1 = std::min(h, ry + rh);
    if (x0 >= x1 || y0 >= y1) return;
    for (int by = y0; by < y1; by += msh) {
        int ey = std::min(y1, by + msh);
        for (int bx = x0; bx < x1; bx += msw) {
            int ex = std::min(x1, bx + msw);
            uint32_t sr = 0, sg = 0, sb_c = 0, sa = 0, cnt = 0;
            for (int y = by; y < ey; ++y) {
                for (int x = bx; x < ex; ++x) {
                    const uint8_t *p = px + ((size_t)y * (size_t)w + (size_t)x) * 4;
                    sr += p[0]; sg += p[1]; sb_c += p[2]; sa += p[3]; ++cnt;
                }
            }
            uint8_t r = (uint8_t)(sr / cnt), g = (uint8_t)(sg / cnt);
            uint8_t b = (uint8_t)(sb_c / cnt), a = (uint8_t)(sa / cnt);
            for (int y = by; y < ey; ++y) {
                for (int x = bx; x < ex; ++x) {
                    uint8_t *p = px + ((size_t)y * (size_t)w + (size_t)x) * 4;
                    p[0] = r; p[1] = g; p[2] = b; p[3] = a;
                }
            }
        }
    }
}

static void blur(uint8_t *px, int w, int h, int radius) {
    if (w <= 0 || h <= 0 || radius <= 0) return;
    if (radius > 1000) radius = 1000;
    std::vector<uint8_t> tmp((size_t)w * (size_t)h * 4);
    for (int y = 0; y < h; ++y) {
        uint32_t sr = 0, sg = 0, sb_c = 0, sa = 0, cnt = 0;
        int init_end = std::min(w - 1, radius);
        for (int x = 0; x <= init_end; ++x) {
            const uint8_t *p = px + ((size_t)y * (size_t)w + (size_t)x) * 4;
            sr += p[0]; sg += p[1]; sb_c += p[2]; sa += p[3]; ++cnt;
        }
        for (int x = 0; x < w; ++x) {
            uint8_t *o = tmp.data() + ((size_t)y * (size_t)w + (size_t)x) * 4;
            o[0] = (uint8_t)(sr / cnt); o[1] = (uint8_t)(sg / cnt);
            o[2] = (uint8_t)(sb_c / cnt); o[3] = (uint8_t)(sa / cnt);
            int rem_x = x - radius;
            if (rem_x >= 0) {
                const uint8_t *p = px + ((size_t)y * (size_t)w + (size_t)rem_x) * 4;
                sr -= p[0]; sg -= p[1]; sb_c -= p[2]; sa -= p[3]; --cnt;
            }
            int add_x = x + radius + 1;
            if (add_x < w) {
                const uint8_t *p = px + ((size_t)y * (size_t)w + (size_t)add_x) * 4;
                sr += p[0]; sg += p[1]; sb_c += p[2]; sa += p[3]; ++cnt;
            }
        }
    }
    for (int x = 0; x < w; ++x) {
        uint32_t sr = 0, sg = 0, sb_c = 0, sa = 0, cnt = 0;
        int init_end = std::min(h - 1, radius);
        for (int y = 0; y <= init_end; ++y) {
            const uint8_t *p = tmp.data() + ((size_t)y * (size_t)w + (size_t)x) * 4;
            sr += p[0]; sg += p[1]; sb_c += p[2]; sa += p[3]; ++cnt;
        }
        for (int y = 0; y < h; ++y) {
            uint8_t *o = px + ((size_t)y * (size_t)w + (size_t)x) * 4;
            o[0] = (uint8_t)(sr / cnt); o[1] = (uint8_t)(sg / cnt);
            o[2] = (uint8_t)(sb_c / cnt); o[3] = (uint8_t)(sa / cnt);
            int rem_y = y - radius;
            if (rem_y >= 0) {
                const uint8_t *p = tmp.data() + ((size_t)rem_y * (size_t)w + (size_t)x) * 4;
                sr -= p[0]; sg -= p[1]; sb_c -= p[2]; sa -= p[3]; --cnt;
            }
            int add_y = y + radius + 1;
            if (add_y < h) {
                const uint8_t *p = tmp.data() + ((size_t)add_y * (size_t)w + (size_t)x) * 4;
                sr += p[0]; sg += p[1]; sb_c += p[2]; sa += p[3]; ++cnt;
            }
        }
    }
}

static void rgba_to_bgra_bottom_up(const uint8_t *rgba, uint8_t *bgra, int w, int h) noexcept {
    for (int y = 0; y < h; ++y) {
        const uint8_t *src = rgba + (size_t)(h - 1 - y) * (size_t)w * 4;
        uint8_t *dst = bgra + (size_t)y * (size_t)w * 4;
        for (int x = 0; x < w; ++x) {
            dst[x * 4 + 0] = src[x * 4 + 2];
            dst[x * 4 + 1] = src[x * 4 + 1];
            dst[x * 4 + 2] = src[x * 4 + 0];
            dst[x * 4 + 3] = src[x * 4 + 3];
        }
    }
}

static void bgra_bottom_up_to_rgba(const uint8_t *bgra, uint8_t *rgba, int w, int h) noexcept {
    for (int y = 0; y < h; ++y) {
        const uint8_t *src = bgra + (size_t)(h - 1 - y) * (size_t)w * 4;
        uint8_t *dst = rgba + (size_t)y * (size_t)w * 4;
        for (int x = 0; x < w; ++x) {
            dst[x * 4 + 0] = src[x * 4 + 2];
            dst[x * 4 + 1] = src[x * 4 + 1];
            dst[x * 4 + 2] = src[x * 4 + 0];
            dst[x * 4 + 3] = src[x * 4 + 3];
        }
    }
}

static bool encode_png(const uint8_t *rgba, int w, int h, int level, std::vector<uint8_t> &out) {
    if (w <= 0 || h <= 0) return false;
    if (level < 0 || level > 9) level = Z_DEFAULT_COMPRESSION;
    const size_t row_bytes = (size_t)w * 4;
    std::vector<uint8_t> raw((row_bytes + 1) * (size_t)h);
    for (int y = 0; y < h; ++y) {
        raw[(size_t)y * (row_bytes + 1)] = 0;
        std::memcpy(raw.data() + (size_t)y * (row_bytes + 1) + 1, rgba + (size_t)y * row_bytes, row_bytes);
    }
    uLongf zlen = compressBound((uLong)raw.size());
    std::vector<uint8_t> zbuf(zlen);
    if (compress2(zbuf.data(), &zlen, raw.data(), (uLong)raw.size(), level) != Z_OK) return false;
    zbuf.resize(zlen);
    out.clear();
    out.reserve(64 + zbuf.size());
    static constexpr uint8_t kSig[8] = {0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a};
    out.insert(out.end(), kSig, kSig + 8);
    auto put_u32 = [&](uint32_t v) {
        out.push_back((uint8_t)((v >> 24) & 0xffu));
        out.push_back((uint8_t)((v >> 16) & 0xffu));
        out.push_back((uint8_t)((v >> 8) & 0xffu));
        out.push_back((uint8_t)(v & 0xffu));
    };
    auto put_chunk = [&](const char tag[4], const uint8_t *payload, size_t len) {
        put_u32((uint32_t)len);
        out.insert(out.end(), (const uint8_t *)tag, (const uint8_t *)tag + 4);
        if (len > 0) out.insert(out.end(), payload, payload + len);
        uLong c = crc32(0L, Z_NULL, 0);
        c = crc32(c, (const Bytef *)tag, 4);
        if (len > 0) c = crc32(c, payload, (uInt)len);
        put_u32((uint32_t)c);
    };
    uint8_t ihdr[13] = {
        (uint8_t)((w >> 24) & 0xff), (uint8_t)((w >> 16) & 0xff), (uint8_t)((w >> 8) & 0xff), (uint8_t)(w & 0xff),
        (uint8_t)((h >> 24) & 0xff), (uint8_t)((h >> 16) & 0xff), (uint8_t)((h >> 8) & 0xff), (uint8_t)(h & 0xff),
        8, 6, 0, 0, 0,
    };
    put_chunk("IHDR", ihdr, 13);
    put_chunk("IDAT", zbuf.data(), zbuf.size());
    put_chunk("IEND", nullptr, 0);
    return true;
}
} // namespace retrom_tktk

static VALUE win32api_hash(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, wasm_ptr_t, wasm_ptr_t, wasm_size_t, wasm_size_t, int32_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 5, 5);
                SANDBOX_AWAIT_S(6, rb_num2int, sb()->ref<VALUE>(argv, 0));
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 1);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 2);
                SANDBOX_AWAIT_S(7, rb_num2int, sb()->ref<VALUE>(argv, 3));
                if (SANDBOX_SLOT(7) < 0) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_string_value_ptr, &SANDBOX_SLOT(0));
                SANDBOX_AWAIT_S(4, get_bytesize, SANDBOX_SLOT(0));
                SANDBOX_AWAIT(rb_str_modify, SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(3, rb_string_value_ptr, &SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(5, get_bytesize, SANDBOX_SLOT(1));
                if (SANDBOX_SLOT(4) < (wasm_size_t)SANDBOX_SLOT(7)) return SANDBOX_FALSE;
                if (SANDBOX_SLOT(7) > 0) sb()->check_bounds(SANDBOX_SLOT(2), (wasm_size_t)SANDBOX_SLOT(7));
                if (SANDBOX_SLOT(5) > 0) sb()->check_bounds(SANDBOX_SLOT(3), SANDBOX_SLOT(5));
                return SANDBOX_BOOL_TO_VALUE(retrom_hash::compute(
                    SANDBOX_SLOT(6),
                    SANDBOX_SLOT(7) > 0 ? &sb()->ref<uint8_t>(SANDBOX_SLOT(2)) : nullptr,
                    (size_t)SANDBOX_SLOT(7),
                    SANDBOX_SLOT(5) > 0 ? &sb()->ref<uint8_t>(SANDBOX_SLOT(3)) : nullptr,
                    (size_t)SANDBOX_SLOT(5),
                    SANDBOX_VALUE_TO_BOOL(sb()->ref<VALUE>(argv, 4))
                ));
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_blend_blt(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, VALUE, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 10, 10);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 3);
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(1), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(3, rb_num2int, sb()->ref<VALUE>(argv, 1));
                SANDBOX_AWAIT_S(4, rb_num2int, sb()->ref<VALUE>(argv, 2));
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 4));
                SANDBOX_AWAIT_S(6, rb_num2int, sb()->ref<VALUE>(argv, 5));
                SANDBOX_AWAIT_S(7, rb_num2int, sb()->ref<VALUE>(argv, 6));
                SANDBOX_AWAIT_S(8, rb_num2int, sb()->ref<VALUE>(argv, 7));
                SANDBOX_AWAIT_S(9, rb_num2int, sb()->ref<VALUE>(argv, 8));
                SANDBOX_AWAIT_S(10, rb_num2int, sb()->ref<VALUE>(argv, 9));
                SANDBOX_GUARD_L({
                    Bitmap *dst = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    Bitmap *src = get_private_data<Bitmap>(SANDBOX_SLOT(1));
                    if (!dst || !src || dst->isDisposed() || src->isDisposed()) {
                        SANDBOX_SLOT(2) = SANDBOX_FALSE;
                    } else {
                        int dw = dst->getWidth(sb().e), dh = dst->getHeight(sb().e);
                        int sw = src->getWidth(sb().e), sh = src->getHeight(sb().e);
                        if (!sb().e.is_error() && dw > 0 && dh > 0 && sw > 0 && sh > 0) {
                            std::vector<uint8_t> dbuf((size_t)dw * (size_t)dh * 4);
                            std::vector<uint8_t> sbuf;
                            dst->getRaw(sb().e, dbuf.data(), (int)dbuf.size());
                            const uint8_t *sptr = dbuf.data();
                            if (dst != src) {
                                sbuf.resize((size_t)sw * (size_t)sh * 4);
                                src->getRaw(sb().e, sbuf.data(), (int)sbuf.size());
                                sptr = sbuf.data();
                            } else {
                                sbuf = dbuf;
                                sptr = sbuf.data();
                            }
                            if (!sb().e.is_error()) {
                                retrom_tktk::blend_blt(
                                    dbuf.data(), dw, dh, SANDBOX_SLOT(3), SANDBOX_SLOT(4),
                                    sptr, sw, sh, SANDBOX_SLOT(5), SANDBOX_SLOT(6),
                                    SANDBOX_SLOT(7), SANDBOX_SLOT(8), SANDBOX_SLOT(9), SANDBOX_SLOT(10)
                                );
                                dst->replaceRaw(sb().e, dbuf.data(), (int)dbuf.size());
                            }
                        }
                        SANDBOX_SLOT(2) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                    }
                });
                return SANDBOX_SLOT(2);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_blur(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 2, 2);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_AWAIT_S(1, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(1))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_num2int, sb()->ref<VALUE>(argv, 1));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    if (!bmp || bmp->isDisposed()) {
                        SANDBOX_SLOT(1) = SANDBOX_FALSE;
                    } else {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        if (!sb().e.is_error() && w > 0 && h > 0 && SANDBOX_SLOT(2) > 0) {
                            std::vector<uint8_t> buf((size_t)w * (size_t)h * 4);
                            bmp->getRaw(sb().e, buf.data(), (int)buf.size());
                            if (!sb().e.is_error()) {
                                retrom_tktk::blur(buf.data(), w, h, SANDBOX_SLOT(2));
                                bmp->replaceRaw(sb().e, buf.data(), (int)buf.size());
                            }
                        }
                        SANDBOX_SLOT(1) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                    }
                });
                return SANDBOX_SLOT(1);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_change_tone(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, int32_t, int32_t, int32_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 5, 5);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_AWAIT_S(1, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(1))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_num2int, sb()->ref<VALUE>(argv, 1));
                SANDBOX_AWAIT_S(3, rb_num2int, sb()->ref<VALUE>(argv, 2));
                SANDBOX_AWAIT_S(4, rb_num2int, sb()->ref<VALUE>(argv, 3));
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 4));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    if (!bmp || bmp->isDisposed()) {
                        SANDBOX_SLOT(1) = SANDBOX_FALSE;
                    } else {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        if (!sb().e.is_error() && w > 0 && h > 0) {
                            std::vector<uint8_t> buf((size_t)w * (size_t)h * 4);
                            bmp->getRaw(sb().e, buf.data(), (int)buf.size());
                            if (!sb().e.is_error()) {
                                retrom_tktk::change_tone(buf.data(), w, h, SANDBOX_SLOT(2), SANDBOX_SLOT(3), SANDBOX_SLOT(4), SANDBOX_SLOT(5));
                                bmp->replaceRaw(sb().e, buf.data(), (int)buf.size());
                            }
                        }
                        SANDBOX_SLOT(1) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                    }
                });
                return SANDBOX_SLOT(1);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_clip_mask(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, VALUE, int32_t, int32_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 5, 5);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 1);
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(1), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(3, rb_num2int, sb()->ref<VALUE>(argv, 2));
                SANDBOX_AWAIT_S(4, rb_num2int, sb()->ref<VALUE>(argv, 3));
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 4));
                SANDBOX_GUARD_L({
                    Bitmap *dst = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    Bitmap *mask = get_private_data<Bitmap>(SANDBOX_SLOT(1));
                    if (!dst || !mask || dst->isDisposed() || mask->isDisposed()) {
                        SANDBOX_SLOT(2) = SANDBOX_FALSE;
                    } else {
                        int dw = dst->getWidth(sb().e), dh = dst->getHeight(sb().e);
                        int mw = mask->getWidth(sb().e), mh = mask->getHeight(sb().e);
                        if (!sb().e.is_error() && dw > 0 && dh > 0 && mw > 0 && mh > 0) {
                            std::vector<uint8_t> dbuf((size_t)dw * (size_t)dh * 4);
                            std::vector<uint8_t> mbuf((size_t)mw * (size_t)mh * 4);
                            dst->getRaw(sb().e, dbuf.data(), (int)dbuf.size());
                            mask->getRaw(sb().e, mbuf.data(), (int)mbuf.size());
                            if (!sb().e.is_error()) {
                                retrom_tktk::clip_mask(dbuf.data(), dw, dh, mbuf.data(), mw, mh, SANDBOX_SLOT(3), SANDBOX_SLOT(4), SANDBOX_SLOT(5));
                                dst->replaceRaw(sb().e, dbuf.data(), (int)dbuf.size());
                            }
                        }
                        SANDBOX_SLOT(2) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                    }
                });
                return SANDBOX_SLOT(2);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_mosaic(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 7, 7);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_AWAIT_S(1, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(1))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(2, rb_num2int, sb()->ref<VALUE>(argv, 1));
                SANDBOX_AWAIT_S(3, rb_num2int, sb()->ref<VALUE>(argv, 2));
                SANDBOX_AWAIT_S(4, rb_num2int, sb()->ref<VALUE>(argv, 3));
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 4));
                SANDBOX_AWAIT_S(6, rb_num2int, sb()->ref<VALUE>(argv, 5));
                SANDBOX_AWAIT_S(7, rb_num2int, sb()->ref<VALUE>(argv, 6));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    if (!bmp || bmp->isDisposed()) {
                        SANDBOX_SLOT(1) = SANDBOX_FALSE;
                    } else {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        if (!sb().e.is_error() && w > 0 && h > 0) {
                            std::vector<uint8_t> buf((size_t)w * (size_t)h * 4);
                            bmp->getRaw(sb().e, buf.data(), (int)buf.size());
                            if (!sb().e.is_error()) {
                                retrom_tktk::mosaic(buf.data(), w, h, SANDBOX_SLOT(2), SANDBOX_SLOT(3), SANDBOX_SLOT(4), SANDBOX_SLOT(5), SANDBOX_SLOT(6), SANDBOX_SLOT(7));
                                bmp->replaceRaw(sb().e, buf.data(), (int)buf.size());
                            }
                        }
                        SANDBOX_SLOT(1) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                    }
                });
                return SANDBOX_SLOT(1);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_get_pixels(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, VALUE, wasm_ptr_t, wasm_size_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 3, 3);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 1);
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 2));
                if (SANDBOX_SLOT(5) <= 0) return SANDBOX_FALSE;
                SANDBOX_AWAIT(rb_str_modify, SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(3, rb_string_value_ptr, &SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(4, get_bytesize, SANDBOX_SLOT(1));
                if (SANDBOX_SLOT(4) < (wasm_size_t)SANDBOX_SLOT(5)) return SANDBOX_FALSE;
                sb()->check_bounds(SANDBOX_SLOT(3), (wasm_size_t)SANDBOX_SLOT(5));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    if (!bmp || bmp->isDisposed()) {
                        SANDBOX_SLOT(2) = SANDBOX_FALSE;
                    } else {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        size_t need = (size_t)w * (size_t)h * 4;
                        if (sb().e.is_error() || w <= 0 || h <= 0 || (size_t)SANDBOX_SLOT(5) < need) {
                            SANDBOX_SLOT(2) = SANDBOX_FALSE;
                        } else {
                            std::vector<uint8_t> rgba(need);
                            bmp->getRaw(sb().e, rgba.data(), (int)need);
                            if (!sb().e.is_error()) {
                                retrom_tktk::rgba_to_bgra_bottom_up(rgba.data(), &sb()->ref<uint8_t>(SANDBOX_SLOT(3)), w, h);
                                SANDBOX_SLOT(2) = SANDBOX_TRUE;
                            } else {
                                SANDBOX_SLOT(2) = SANDBOX_FALSE;
                            }
                        }
                    }
                });
                return SANDBOX_SLOT(2);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_set_pixels(int32_t argc, wasm_ptr_t argv, VALUE self) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, VALUE, wasm_ptr_t, wasm_size_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 3, 3);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_SLOT(1) = sb()->ref<VALUE>(argv, 1);
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(5, rb_num2int, sb()->ref<VALUE>(argv, 2));
                if (SANDBOX_SLOT(5) <= 0) return SANDBOX_FALSE;
                SANDBOX_AWAIT_S(3, rb_string_value_ptr, &SANDBOX_SLOT(1));
                SANDBOX_AWAIT_S(4, get_bytesize, SANDBOX_SLOT(1));
                if (SANDBOX_SLOT(4) < (wasm_size_t)SANDBOX_SLOT(5)) return SANDBOX_FALSE;
                sb()->check_bounds(SANDBOX_SLOT(3), (wasm_size_t)SANDBOX_SLOT(5));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    if (!bmp || bmp->isDisposed()) {
                        SANDBOX_SLOT(2) = SANDBOX_FALSE;
                    } else {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        size_t need = (size_t)w * (size_t)h * 4;
                        if (sb().e.is_error() || w <= 0 || h <= 0 || (size_t)SANDBOX_SLOT(5) < need) {
                            SANDBOX_SLOT(2) = SANDBOX_FALSE;
                        } else {
                            std::vector<uint8_t> rgba(need);
                            retrom_tktk::bgra_bottom_up_to_rgba(&sb()->ref<uint8_t>(SANDBOX_SLOT(3)), rgba.data(), w, h);
                            bmp->replaceRaw(sb().e, rgba.data(), (int)need);
                            SANDBOX_SLOT(2) = sb().e.is_error() ? SANDBOX_FALSE : SANDBOX_TRUE;
                        }
                    }
                });
                return SANDBOX_SLOT(2);
            }
            return SANDBOX_FALSE;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

static VALUE win32api_tktk_encode_png(int32_t argc, wasm_ptr_t argv, VALUE self) {
    static thread_local std::vector<uint8_t> png_bytes;
    struct coro : boost::asio::coroutine {
        typedef decl_slots<VALUE, VALUE, wasm_ptr_t, int32_t> slots;
        VALUE operator()(int32_t argc, wasm_ptr_t argv, VALUE self) {
            BOOST_ASIO_CORO_REENTER (this) {
                SANDBOX_AWAIT(check_arity, argc, 2, 2);
                SANDBOX_SLOT(0) = sb()->ref<VALUE>(argv, 0);
                SANDBOX_AWAIT_S(1, rb_obj_is_kind_of, SANDBOX_SLOT(0), bitmap_class);
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(1))) return SANDBOX_NIL;
                SANDBOX_AWAIT_S(3, rb_num2int, sb()->ref<VALUE>(argv, 1));
                SANDBOX_GUARD_L({
                    Bitmap *bmp = get_private_data<Bitmap>(SANDBOX_SLOT(0));
                    png_bytes.clear();
                    if (bmp && !bmp->isDisposed()) {
                        int w = bmp->getWidth(sb().e), h = bmp->getHeight(sb().e);
                        if (!sb().e.is_error() && w > 0 && h > 0) {
                            std::vector<uint8_t> rgba((size_t)w * (size_t)h * 4);
                            bmp->getRaw(sb().e, rgba.data(), (int)rgba.size());
                            if (!sb().e.is_error()) {
                                retrom_tktk::encode_png(rgba.data(), w, h, SANDBOX_SLOT(3), png_bytes);
                            }
                        }
                    }
                });
                if (png_bytes.empty()) return SANDBOX_NIL;
                SANDBOX_AWAIT_S(1, rb_str_new_cstr, "");
                SANDBOX_AWAIT(rb_str_resize, SANDBOX_SLOT(1), (wasm_size_t)png_bytes.size());
                SANDBOX_AWAIT_S(2, rb_string_value_ptr, &SANDBOX_SLOT(1));
                sb()->check_bounds(SANDBOX_SLOT(2), (wasm_size_t)png_bytes.size());
                std::memcpy(&sb()->ref<uint8_t>(SANDBOX_SLOT(2)), png_bytes.data(), png_bytes.size());
                png_bytes.clear();
                return SANDBOX_SLOT(1);
            }
            return SANDBOX_NIL;
        }
    };
    return sb()->bind<struct coro>()()(argc, argv, self);
}

'''

WIN32_IMPL_ANCHOR = "module Win32API_Impl\n"
WFCRYPT_IMPL = (
    "module Win32API_Impl\n"
    "\tmodule Kernel32\n"
    "\t\tmodule EncodingHelper\n"
    "\t\t\tdef self.encoding_for(codepage, raw = nil)\n"
    "\t\t\t\tcase codepage.to_i\n"
    "\t\t\t\twhen 65001\n"
    "\t\t\t\t\tEncoding::UTF_8\n"
    "\t\t\t\twhen 932\n"
    "\t\t\t\t\tEncoding::Windows_31J\n"
    "\t\t\t\twhen 936\n"
    "\t\t\t\t\tEncoding::GBK\n"
    "\t\t\t\twhen 950\n"
    "\t\t\t\t\tEncoding::Big5\n"
    "\t\t\t\twhen 949\n"
    "\t\t\t\t\tEncoding::CP949\n"
    "\t\t\t\twhen 1252\n"
    "\t\t\t\t\tEncoding::Windows_1252\n"
    "\t\t\t\telse\n"
    "\t\t\t\t\tif raw && !raw.dup.force_encoding(Encoding::UTF_8).valid_encoding?\n"
    "\t\t\t\t\t\tEncoding::Windows_31J\n"
    "\t\t\t\t\telse\n"
    "\t\t\t\t\t\tEncoding::UTF_8\n"
    "\t\t\t\t\tend\n"
    "\t\t\t\tend\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass MultiByteToWideChar\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6 || !args[2].is_a?(String)\n"
    "\t\t\t\tcodepage, _flags, src, src_len, dst, dst_cch = args\n"
    "\t\t\t\traw = src.b\n"
    "\t\t\t\tif src_len.to_i < 0\n"
    "\t\t\t\t\tnul = raw.index(\"\\x00\".b)\n"
    "\t\t\t\t\tslice = nul ? raw.byteslice(0, nul + 1) : raw + \"\\x00\".b\n"
    "\t\t\t\telse\n"
    "\t\t\t\t\tslice = raw.byteslice(0, src_len.to_i) || \"\".b\n"
    "\t\t\t\tend\n"
    "\t\t\t\tenc = EncodingHelper.encoding_for(codepage, slice)\n"
    "\t\t\t\twide = slice.dup.force_encoding(enc).encode(Encoding::UTF_16LE, invalid: :replace, undef: :replace).b\n"
    "\t\t\t\tunits = wide.bytesize / 2\n"
    "\t\t\t\treturn units if dst.nil? || dst_cch.to_i <= 0\n"
    "\t\t\t\treturn 0 unless dst.is_a?(String)\n"
    "\t\t\t\tlimit = [wide.bytesize, dst_cch.to_i * 2, dst.bytesize].min\n"
    "\t\t\t\tlimit -= (limit % 2)\n"
    "\t\t\t\tmemcpy_string(dst, wide.byteslice(0, limit))\n"
    "\t\t\t\tlimit / 2\n"
    "\t\t\trescue\n"
    "\t\t\t\t0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass WideCharToMultiByte\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6 || !args[2].is_a?(String)\n"
    "\t\t\t\tcodepage, _flags, src, src_cch, dst, dst_bytes = args\n"
    "\t\t\t\traw = src.b\n"
    "\t\t\t\tif src_cch.to_i < 0\n"
    "\t\t\t\t\ti = 0\n"
    "\t\t\t\t\twhile i + 1 < raw.bytesize\n"
    "\t\t\t\t\t\tbreak if raw.getbyte(i) == 0 && raw.getbyte(i + 1) == 0\n"
    "\t\t\t\t\t\ti += 2\n"
    "\t\t\t\t\tend\n"
    "\t\t\t\t\tslice = (i + 1 < raw.bytesize) ? raw.byteslice(0, i + 2) : (raw.byteslice(0, raw.bytesize - (raw.bytesize % 2)) + \"\\x00\\x00\".b)\n"
    "\t\t\t\telse\n"
    "\t\t\t\t\tslice = raw.byteslice(0, src_cch.to_i * 2) || \"\".b\n"
    "\t\t\t\tend\n"
    "\t\t\t\tenc = EncodingHelper.encoding_for(codepage)\n"
    "\t\t\t\tmb = slice.dup.force_encoding(Encoding::UTF_16LE).encode(enc, invalid: :replace, undef: :replace).b\n"
    "\t\t\t\treturn mb.bytesize if dst.nil? || dst_bytes.to_i <= 0\n"
    "\t\t\t\treturn 0 unless dst.is_a?(String)\n"
    "\t\t\t\tlimit = [mb.bytesize, dst_bytes.to_i, dst.bytesize].min\n"
    "\t\t\t\tmemcpy_string(dst, mb.byteslice(0, limit))\n"
    "\t\t\t\tlimit\n"
    "\t\t\trescue\n"
    "\t\t\t\t0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass RtlZeroMemory\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 2 || !args[0].is_a?(String)\n"
    "\t\t\t\tlen = [args[1].to_i, args[0].bytesize].min\n"
    "\t\t\t\tmemcpy_string(args[0], \"\\x00\".b * len) if len > 0\n"
    "\t\t\t\t0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\tend\n"
    "\tmodule Wfcrypt\n"
    "\t\tclass Encrypt\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6\n"
    "\t\t\t\tWin32API._mkxp_rijndael_cbc(true, args[0], args[1], args[2], args[3], args[4], args[5]) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Decrypt\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6\n"
    "\t\t\t\tWin32API._mkxp_rijndael_cbc(false, args[0], args[1], args[2], args[3], args[4], args[5]) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\tend\n"
    "\tWFcrypt = Wfcrypt\n"
    "\tmodule Wfgallery\n"
    "\t\tclass Encrypt\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6\n"
    "\t\t\t\tWin32API._mkxp_rijndael_cbc(true, args[0], args[1], args[2], args[3], args[4], args[5]) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Decrypt\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 6\n"
    "\t\t\t\tWin32API._mkxp_rijndael_cbc(false, args[0], args[1], args[2], args[3], args[4], args[5]) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Md5digest\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(0, args[0], args[1], args[2], false) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Sha1digest\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(1, args[0], args[1], args[2], false) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Sha512digest\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(2, args[0], args[1], args[2], false) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Md5hash\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(0, args[0], args[1], args[2], true) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Sha1hash\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(1, args[0], args[1], args[2], true) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Sha512hash\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn 0 if args.length < 3\n"
    "\t\t\t\tWin32API._mkxp_hash(2, args[0], args[1], args[2], true) ? 1 : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\tend\n"
    "\tWFGallery = Wfgallery\n"
    "\tmodule Tktk_bitmap\n"
    "\t\tdef self.resolve_bitmap(bmp_id)\n"
    "\t\t\treturn nil unless bmp_id.is_a?(Integer) && bmp_id != 0\n"
    "\t\t\tobj = ObjectSpace._id2ref(bmp_id)\n"
    "\t\t\t(defined?(Bitmap) && obj.is_a?(Bitmap) && !obj.disposed?) ? obj : nil\n"
    "\t\trescue\n"
    "\t\t\tnil\n"
    "\t\tend\n"
    "\t\tclass BlendBlt\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 10\n"
    "\t\t\t\tdst = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\tsrc = Tktk_bitmap.resolve_bitmap(args[3])\n"
    "\t\t\t\treturn -545999 unless dst && src\n"
    "\t\t\t\tWin32API._mkxp_tktk_blend_blt(dst, args[1].to_i, args[2].to_i, src, args[4].to_i, args[5].to_i, args[6].to_i, args[7].to_i, args[8].to_i, args[9].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Blur\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 2\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp\n"
    "\t\t\t\tWin32API._mkxp_tktk_blur(bmp, args[1].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass ChangeTone\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 5\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp\n"
    "\t\t\t\tWin32API._mkxp_tktk_change_tone(bmp, args[1].to_i, args[2].to_i, args[3].to_i, args[4].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass ClipMask\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 5\n"
    "\t\t\t\tdst = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\tmask = Tktk_bitmap.resolve_bitmap(args[1])\n"
    "\t\t\t\treturn -545999 unless dst && mask\n"
    "\t\t\t\tWin32API._mkxp_tktk_clip_mask(dst, mask, args[2].to_i, args[3].to_i, args[4].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass InvertColor\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 1\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp\n"
    "\t\t\t\tbmp._kgl_invert\n"
    "\t\t\t\t0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass Mosaic\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 7\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp\n"
    "\t\t\t\tWin32API._mkxp_tktk_mosaic(bmp, args[1].to_i, args[2].to_i, args[3].to_i, args[4].to_i, args[5].to_i, args[6].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass GetPixelData\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 3\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp && args[1].is_a?(String)\n"
    "\t\t\t\tWin32API._mkxp_tktk_get_pixels(bmp, args[1], args[2].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SetPixelData\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 3\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\treturn -545999 unless bmp && args[1].is_a?(String)\n"
    "\t\t\t\tWin32API._mkxp_tktk_set_pixels(bmp, args[1], args[2].to_i) ? 0 : -1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass PngSaveA\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -545999 if args.length < 2\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[1])\n"
    "\t\t\t\treturn -545999 unless bmp\n"
    "\t\t\t\tlevel = args.length >= 3 ? args[2].to_i : 6\n"
    "\t\t\t\tpng = Win32API._mkxp_tktk_encode_png(bmp, level)\n"
    "\t\t\t\treturn -1 unless png.is_a?(String) && !png.empty?\n"
    "\t\t\t\tpath = args[0].to_s.tr(\"\\\\\", \"/\")\n"
    "\t\t\t\tFile.open(path, \"wb\") { |f| f.write(png) }\n"
    "\t\t\t\t0\n"
    "\t\t\trescue\n"
    "\t\t\t\t-1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tPngSave = PngSaveA\n"
    "\t\tclass ChangeSize\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\treturn -110002 if args.length < 3\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\tw = args[1].to_i\n"
    "\t\t\t\th = args[2].to_i\n"
    "\t\t\t\treturn -110002 unless bmp && w > 0 && h > 0\n"
    "\t\t\t\tbmp.send(:initialize, w, h)\n"
    "\t\t\t\t0\n"
    "\t\t\trescue\n"
    "\t\t\t\t-110002\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass GetAddress\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tbmp = Tktk_bitmap.resolve_bitmap(args[0])\n"
    "\t\t\t\tbmp ? args[0].to_i : 0\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass GetGameHWND\n"
    "\t\t\tdef call(_args); 1; end\n"
    "\t\tend\n"
    "\t\tclass Version\n"
    "\t\t\tdef call(_args); 0x00010206; end\n"
    "\t\tend\n"
    "\tend\n"
    "\tHn_rg_bitmap = Tktk_bitmap\n"
    "\tHn_rx_bitmap = Tktk_bitmap\n"
    "\tmodule Steam_api\n"
    "\t\t@@achievements = {}\n"
    "\t\t@@stats = {}\n"
    "\t\tdef self.achievements; @@achievements; end\n"
    "\t\tdef self.stats; @@stats; end\n"
    "\t\tclass SteamAPI_RestartAppIfNecessary; def call(_args); 0; end; end\n"
    "\t\tclass SteamAPI_Init; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_Shutdown; def call(_args); 0; end; end\n"
    "\t\tclass SteamAPI_RunCallbacks; def call(_args); 0; end; end\n"
    "\t\tclass SteamAPI_GetHSteamUser; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_GetHSteamPipe; def call(_args); 1; end; end\n"
    "\t\tclass SteamInternal_CreateInterface; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamClient_GetISteamUserStats; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamClient_GetISteamApps; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamApps_BIsSubscribed; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamApps_BIsDlcInstalled; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_RequestCurrentStats; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_StoreStats; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_SetAchievement\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tSteam_api.achievements[args[1].to_s] = true if args.length >= 2\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SteamAPI_ISteamUserStats_ClearAchievement\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tSteam_api.achievements.delete(args[1].to_s) if args.length >= 2\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetAchievement\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tif args.length >= 3 && args[2].is_a?(String) && args[2].bytesize > 0\n"
    "\t\t\t\t\targs[2].setbyte(0, Steam_api.achievements[args[1].to_s] ? 1 : 0)\n"
    "\t\t\t\tend\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetAchievementAndUnlockTime\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tif args.length >= 3 && args[2].is_a?(String) && args[2].bytesize > 0\n"
    "\t\t\t\t\targs[2].setbyte(0, Steam_api.achievements[args[1].to_s] ? 1 : 0)\n"
    "\t\t\t\tend\n"
    "\t\t\t\tif args.length >= 4 && args[3].is_a?(String) && args[3].bytesize >= 4\n"
    "\t\t\t\t\tmemcpy_string(args[3], [0].pack(\"L\"))\n"
    "\t\t\t\tend\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SteamAPI_ISteamUserStats_SetStat\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tSteam_api.stats[args[1].to_s] = args[2] if args.length >= 3\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tSteamAPI_ISteamUserStats_SetStat0 = SteamAPI_ISteamUserStats_SetStat\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetStat\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tif args.length >= 3 && args[2].is_a?(String) && args[2].bytesize >= 4\n"
    "\t\t\t\t\tv = Steam_api.stats[args[1].to_s]\n"
    "\t\t\t\t\tmemcpy_string(args[2], [v.to_i].pack(\"l\"))\n"
    "\t\t\t\tend\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tSteamAPI_ISteamUserStats_GetStat0 = SteamAPI_ISteamUserStats_GetStat\n"
    "\t\tclass SteamAPI_ISteamUserStats_UpdateAvgRateStat; def call(_args); 1; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_ResetAllStats\n"
    "\t\t\tdef call(args)\n"
    "\t\t\t\tSteam_api.stats.clear\n"
    "\t\t\t\tSteam_api.achievements.clear if args.length >= 2 && args[1].to_i != 0\n"
    "\t\t\t\t1\n"
    "\t\t\tend\n"
    "\t\tend\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetNumAchievements; def call(_args); 0; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetAchievementName; def call(_args); \"\"; end; end\n"
    "\t\tclass SteamAPI_ISteamUserStats_GetAchievementDisplayAttribute; def call(_args); \"\"; end; end\n"
    "\tend\n"
    "\tSteam_api64 = Steam_api\n"
    "\tmodule Backgroundrunning\n"
    "\t\tclass Start; def call(_args); 1; end; end\n"
    "\t\tclass Stop; def call(_args); 1; end; end\n"
    "\t\tclass OnFocus; def call(_args); 1; end; end\n"
    "\tend\n"
    "\tBackgroundRunning = Backgroundrunning\n"
)

FS_ROOT_FONT_OLD = (
    '  if (strcmp(buffer, "fonts") == 0)\n'
    '    PHYSFS_enumerate(*dir == 0 ? fname : (std::string(dir) + \'/\' + fname).c_str(), fontSetEnumCB, data);\n'
)
FS_ROOT_FONT_NEW = (
    '  if (strcmp(buffer, "fonts") == 0)\n'
    '    PHYSFS_enumerate(*dir == 0 ? fname : (std::string(dir) + \'/\' + fname).c_str(), fontSetEnumCB, data);\n'
    "  else\n"
    "    fontSetEnumCB(data, dir, fname);\n"
)

FS_DIR_CACHE_OLD = (
    "  if (stat.filetype == PHYSFS_FILETYPE_DIRECTORY) {\n"
    "    /* Create a new list for this directory */\n"
)
FS_DIR_CACHE_NEW = (
    "  if (stat.filetype == PHYSFS_FILETYPE_DIRECTORY) {\n"
    "    data.p->pathCache.insert(lowerCase, mixedCase);\n"
    "    /* Create a new list for this directory */\n"
)

FS_WRITE_PARENT_OLD = (
    "      // If the path doesn't exist but its parent does,\n"
    "      // create the parent directory in the PhysFS write directory\n"
    "      // since it might only exist in PhysFS's read-only search path\n"
    "      if (!exists) {\n"
    "        std::string suffix_parent = pop_last_path_element(suffix);\n"
    "        if (suffix_parent.empty() || suffix_parent.front() != '/') {\n"
    "          suffix_parent = '/' + suffix_parent;\n"
    "        }\n"
    '        if (suffix_parent != "/" && PHYSFS_exists((write_path_prefix + suffix_parent).c_str())) {\n'
    "          PHYSFS_mkdir(suffix_parent.c_str());\n"
    "        }\n"
    "      }\n"
)
FS_WRITE_PARENT_NEW = (
    "      // Ensure the parent directory exists in the PhysFS write directory even\n"
    "      // when overwriting or updating an existing file from the read-only search path.\n"
    "      {\n"
    "        std::string suffix_parent = pop_last_path_element(suffix);\n"
    "        if (suffix_parent.empty() || suffix_parent.front() != '/') {\n"
    "          suffix_parent = '/' + suffix_parent;\n"
    "        }\n"
    '        if (suffix_parent != "/" && PHYSFS_exists((write_path_prefix + suffix_parent).c_str())) {\n'
    "          PHYSFS_mkdir(suffix_parent.c_str());\n"
    "        }\n"
    "      }\n"
)

WASI_JOIN_OLD = '''    std::string joined_path(wasi->fdtable[fd].dir_handle()->path);
    joined_path.push_back('/');
    joined_path.append(wasi->str(path, path_len), path_len);
    joined_path = mkxp_retro::fs->normalize(joined_path.c_str(), false, true);

    // Verify that the joined path is a descendant of the directory corresponding to `fd`
    if (std::strncmp(joined_path.c_str(), wasi->fdtable[fd].dir_handle()->path.c_str(), wasi->fdtable[fd].dir_handle()->path.length()) != 0) {
        return "";
    }

    return joined_path;'''

WASI_JOIN_NEW = '''    const std::string &base = wasi->fdtable[fd].dir_handle()->path;
    std::string joined_path(base);
    joined_path.push_back('/');
    joined_path.append(wasi->str(path, path_len), path_len);
    joined_path = mkxp_retro::fs->normalize(joined_path.c_str(), false, true);

    auto within_base = [&](const char *candidate) -> bool {
        if (candidate == nullptr) {
            return false;
        }
        if (std::strncmp(candidate, base.c_str(), base.length()) != 0) {
            return false;
        }
        return base == "/" || candidate[base.length()] == '\\0' || candidate[base.length()] == '/';
    };

    // Verify that the joined path is a descendant of the directory corresponding to `fd`
    if (!within_base(joined_path.c_str())) {
        return "";
    }

    // Match Windows RGSS case-insensitive semantics for existing game/save paths.
    if (!PHYSFS_exists(joined_path.c_str())) {
        const char *resolved = mkxp_retro::fs->desensitize(joined_path.c_str());
        if (within_base(resolved) && std::strcmp(resolved, joined_path.c_str()) != 0) {
            joined_path = resolved;
        } else {
            size_t slash = joined_path.rfind('/');
            if (slash != std::string::npos && slash > base.length()) {
                std::string parent = joined_path.substr(0, slash);
                if (!PHYSFS_exists(parent.c_str())) {
                    const char *resolved_parent = mkxp_retro::fs->desensitize(parent.c_str());
                    if (within_base(resolved_parent) && std::strcmp(resolved_parent, parent.c_str()) != 0) {
                        joined_path = std::string(resolved_parent) + joined_path.substr(slash);
                    }
                }
            }
        }
    }

    return joined_path;'''

WIN32_USER32_OLD = (
    "\t\tclass FindWindowA\n"
    "\t\t\tdef call(args)\n"
    '\t\t\t\tif args[0] == "RGSS Player"\n'
    "\t\t\t\t\treturn 42\n"
    "\t\t\t\telse\n"
    "\t\t\t\t\treturn 0\n"
    "\t\t\t\tend\n"
    "\t\t\tend\n"
    "\t\tend\n"
)
WIN32_USER32_NEW = (
    WIN32_USER32_OLD
    + "\t\tFindWindow = FindWindowA\n"
    + "\n"
    + "\t\tclass GetDesktopWindow\n"
    + "\t\t\tdef call(_args)\n"
    + "\t\t\t\t1\n"
    + "\t\t\tend\n"
    + "\t\tend\n"
    + "\n"
    + "\t\tclass GetWindowRect\n"
    + "\t\t\tdef call(args)\n"
    + "\t\t\t\treturn 0 unless args.length >= 2 && args[1].is_a?(String)\n"
    + "\t\t\t\trect = [0, 0, 640, 480]\n"
    + "\t\t\t\tbegin\n"
    + "\t\t\t\t\trect[2] = Graphics.width\n"
    + "\t\t\t\t\trect[3] = Graphics.height\n"
    + "\t\t\t\trescue\n"
    + "\t\t\t\tend\n"
    + "\t\t\t\tmemcpy_string(args[1], rect.pack('l4'))\n"
    + "\t\t\t\t1\n"
    + "\t\t\tend\n"
    + "\t\tend\n"
    + "\n"
    + "\t\tclass GetSystemMetrics\n"
    + "\t\t\tdef call(args)\n"
    + "\t\t\t\tw = 640\n"
    + "\t\t\t\th = 480\n"
    + "\t\t\t\tbegin\n"
    + "\t\t\t\t\tw = Graphics.width\n"
    + "\t\t\t\t\th = Graphics.height\n"
    + "\t\t\t\trescue\n"
    + "\t\t\t\tend\n"
    + "\t\t\t\tcase args[0].to_i\n"
    + "\t\t\t\twhen 0, 78 then w\n"
    + "\t\t\t\twhen 1, 79 then h\n"
    + "\t\t\t\telse 0\n"
    + "\t\t\t\tend\n"
    + "\t\t\tend\n"
    + "\t\tend\n"
    + "\n"
    + "\t\tclass SystemParametersInfo\n"
    + "\t\t\tdef call(args)\n"
    + "\t\t\t\treturn 0 unless args.length >= 3 && args[0].to_i == 0x30 && args[2].is_a?(String)\n"
    + "\t\t\t\trect = [0, 0, 640, 480]\n"
    + "\t\t\t\tbegin\n"
    + "\t\t\t\t\trect[2] = Graphics.width\n"
    + "\t\t\t\t\trect[3] = Graphics.height\n"
    + "\t\t\t\trescue\n"
    + "\t\t\t\tend\n"
    + "\t\t\t\tmemcpy_string(args[2], rect.pack('l4'))\n"
    + "\t\t\t\t1\n"
    + "\t\t\tend\n"
    + "\t\tend\n"
    + "\t\tSystemParametersInfoA = SystemParametersInfo\n"
)

WIN32_DLL_OLD = (
    '\t\tdll = kappatalize(dll.chomp(".dll"))\n'
    "\t\tfunc = kappatalize(func)\n"
    "\n"
    "\t\tif !System.is_windows? or !NATIVE_ON_WINDOWS\n"
    "\t\t\tif Win32API_Impl.const_defined?(dll)\n"
    "\t\t\t\tdll_impl = Win32API_Impl.const_get(dll)\n"
    "\t\t\t\tif dll_impl.const_defined?(func)\n"
    "\t\t\t\t\t@mkxp_wrap_impl = dll_impl.const_get(func).new\n"
    "\t\t\t\t\treturn\n"
    "\t\t\t\tend\n"
    "\t\t\tend\n"
    "\t\tend\n"
)
WIN32_DLL_NEW = (
    '\t\tdll_base = File.basename(dll.to_s.tr("\\\\", "/")).sub(/\\.dll\\z/i, "")\n'
    "\t\tdll = dll_base.empty? ? \"\" : kappatalize(dll_base)\n"
    "\t\tdll_lower = dll_base.empty? ? \"\" : kappatalize(dll_base.downcase)\n"
    "\t\tfunc_str = func.to_s.dup\n"
    "\t\tfunc = func_str.empty? ? \"\" : kappatalize(func_str)\n"
    "\n"
    "\t\tif (!System.is_windows? or !NATIVE_ON_WINDOWS) && func =~ /\\A[A-Z][A-Za-z0-9_]*\\z/\n"
    "\t\t\tdll_impl = nil\n"
    "\t\t\tif dll =~ /\\A[A-Z][A-Za-z0-9_]*\\z/ && Win32API_Impl.const_defined?(dll, false)\n"
    "\t\t\t\tdll_impl = Win32API_Impl.const_get(dll, false)\n"
    "\t\t\telsif dll_lower =~ /\\A[A-Z][A-Za-z0-9_]*\\z/ && Win32API_Impl.const_defined?(dll_lower, false)\n"
    "\t\t\t\tdll_impl = Win32API_Impl.const_get(dll_lower, false)\n"
    "\t\t\tend\n"
    "\t\t\tif dll_impl && dll_impl.const_defined?(func, false)\n"
    "\t\t\t\t@mkxp_wrap_impl = dll_impl.const_get(func, false).new\n"
    "\t\t\t\treturn\n"
    "\t\t\tend\n"
    "\t\tend\n"
)

RGSS1_OPEN_OLD = '''static void*
RGSS_openArchive(PHYSFS_Io *io, const char *, int forWrite, int *claimed)
{
\tif (forWrite)
\t\treturn NULL;

\t/* Version 1 */
\tif (!verifyHeader(io, 1))
\t\treturn NULL;
\telse
\t\t*claimed = 1;

\tRGSS_archiveData *data = new RGSS_archiveData;
\tdata->archiveIo = io;

\tuint32_t magic = RGSS_MAGIC;

\t/* Top level entry list */
\tBoostSet<std::string> &topLevel = data->dirHash[""];

\twhile (true)
\t{
\t\t/* Read filename length,
         * if nothing was read, no files remain */
\t\tuint32_t nameLen;

\t\tif (!readUint32(io, nameLen))
\t\t\tbreak;

\t\tnameLen ^= advanceMagic(magic);

\t\tstatic char nameBuf[512];
\t\tfor (uint32_t i = 0; i < nameLen; ++i)
\t\t{
\t\t\tchar c;
\t\t\tio->read(io, &c, 1);
\t\t\tnameBuf[i] = c ^ (advanceMagic(magic) & 0xFF);
\t\t\tif (nameBuf[i] == '\\\\')
\t\t\t\tnameBuf[i] = '/';
\t\t}

\t\tnameBuf[nameLen] = '\\0';

\t\tuint32_t entrySize;
\t\treadUint32(io, entrySize);
\t\tentrySize ^= advanceMagic(magic);

\t\tRGSS_entryData entry;
\t\tentry.offset = io->tell(io);
\t\tentry.size = entrySize;
\t\tentry.startMagic = magic;

\t\tdata->entryHash.insert(nameBuf, entry);
\t\tprocessDirectories(data, topLevel, nameBuf, nameLen);

\t\tio->seek(io, entry.offset + entry.size);
\t}

\treturn data;
}'''

RGSS1_OPEN_NEW = '''namespace retrom_rgssad {
static bool isValidPathChar(unsigned char c) {
\treturn c >= 0x20 && c != 0x7f;
}

struct BufferedIo {
\tPHYSFS_Io *io;
\tint64_t fileLen;
\tstatic constexpr size_t kBufSize = 262144;
\tuint8_t *buf;
\tint64_t bufStart;
\tsize_t bufLen;

\tBufferedIo(PHYSFS_Io *io_, int64_t fileLen_)
\t\t: io(io_), fileLen(fileLen_), buf(new uint8_t[kBufSize]), bufStart(-1), bufLen(0) {}
\t~BufferedIo() { delete[] buf; }

\tbool readAt(int64_t pos, void *dst, size_t n) {
\t\tif (pos < 0 || pos + (int64_t)n > fileLen)
\t\t\treturn false;
\t\tuint8_t *out = static_cast<uint8_t *>(dst);
\t\tsize_t rem = n;
\t\twhile (rem > 0) {
\t\t\tif (bufStart >= 0 && pos >= bufStart && pos < bufStart + (int64_t)bufLen) {
\t\t\t\tsize_t off = (size_t)(pos - bufStart);
\t\t\t\tsize_t take = std::min(rem, bufLen - off);
\t\t\t\tmemcpy(out, buf + off, take);
\t\t\t\tpos += (int64_t)take;
\t\t\t\tout += take;
\t\t\t\trem -= take;
\t\t\t} else {
\t\t\t\tif (!io->seek(io, (PHYSFS_uint64)pos))
\t\t\t\t\treturn false;
\t\t\t\tsize_t want = (size_t)std::min<int64_t>((int64_t)kBufSize, fileLen - pos);
\t\t\t\tPHYSFS_sint64 got = io->read(io, buf, want);
\t\t\t\tif (got <= 0)
\t\t\t\t\treturn false;
\t\t\t\tbufStart = pos;
\t\t\t\tbufLen = (size_t)got;
\t\t\t}
\t\t}
\t\treturn true;
\t}
};

static bool tryParseV1(BufferedIo &bio, uint32_t initMagic, RGSS_archiveData *out) {
\tuint32_t magic = initMagic;
\tint64_t pos = 8;
\tsize_t entryCount = 0;
\tBoostSet<std::string> *topLevel = nullptr;
\tif (out) {
\t\tout->entryHash.clear();
\t\tout->dirHash.clear();
\t\ttopLevel = &out->dirHash[""];
\t}

\twhile (true) {
\t\tif (pos == bio.fileLen)
\t\t\treturn entryCount > 0;
\t\tif (pos < 8 || pos > bio.fileLen)
\t\t\treturn false;

\t\tuint8_t lenBytes[4];
\t\tif (!bio.readAt(pos, lenBytes, 4))
\t\t\treturn false;
\t\tuint32_t nameLen = ((uint32_t)lenBytes[0]) | ((uint32_t)lenBytes[1] << 8) |
\t\t                   ((uint32_t)lenBytes[2] << 16) | ((uint32_t)lenBytes[3] << 24);
\t\tnameLen ^= advanceMagic(magic);
\t\tif (nameLen == 0 || nameLen >= 512)
\t\t\treturn false;
\t\tif (pos + 4 + (int64_t)nameLen + 4 > bio.fileLen)
\t\t\treturn false;

\t\tchar nameBuf[516];
\t\tif (!bio.readAt(pos + 4, nameBuf, nameLen + 4))
\t\t\treturn false;
\t\tfor (uint32_t i = 0; i < nameLen; ++i) {
\t\t\tnameBuf[i] = (char)((unsigned char)nameBuf[i] ^ (advanceMagic(magic) & 0xFF));
\t\t\tif (!isValidPathChar((unsigned char)nameBuf[i]))
\t\t\t\treturn false;
\t\t\tif (nameBuf[i] == '\\\\')
\t\t\t\tnameBuf[i] = '/';
\t\t}
\t\tuint32_t entrySize = ((uint32_t)(uint8_t)nameBuf[nameLen + 0]) |
\t\t                     ((uint32_t)(uint8_t)nameBuf[nameLen + 1] << 8) |
\t\t                     ((uint32_t)(uint8_t)nameBuf[nameLen + 2] << 16) |
\t\t                     ((uint32_t)(uint8_t)nameBuf[nameLen + 3] << 24);
\t\tentrySize ^= advanceMagic(magic);
\t\tnameBuf[nameLen] = '\\0';

\t\tint64_t entryOffset = pos + 4 + (int64_t)nameLen + 4;
\t\tif ((int64_t)entrySize < 0 || entryOffset + (int64_t)entrySize > bio.fileLen)
\t\t\treturn false;

\t\tif (out) {
\t\t\tRGSS_entryData entry;
\t\t\tentry.offset = entryOffset;
\t\t\tentry.size = entrySize;
\t\t\tentry.startMagic = magic;
\t\t\tout->entryHash.insert(nameBuf, entry);
\t\t\tprocessDirectories(out, *topLevel, nameBuf, nameLen);
\t\t}

\t\t++entryCount;
\t\tpos = entryOffset + (int64_t)entrySize;
\t}
}

static bool recoverAndParseV1(BufferedIo &bio, RGSS_archiveData *out, uint32_t &recovered) {
\tif (bio.fileLen <= 16)
\t\treturn false;

\tuint8_t sample[136];
\tsize_t sampleLen = (size_t)std::min<int64_t>((int64_t)sizeof(sample), bio.fileLen - 8);
\tif (sampleLen < 12 || !bio.readAt(8, sample, sampleLen))
\t\treturn false;

\tuint32_t rawLen = ((uint32_t)sample[0]) | ((uint32_t)sample[1] << 8) |
\t                  ((uint32_t)sample[2] << 16) | ((uint32_t)sample[3] << 24);
\tstatic const char *const kPrefixes[] = {
\t\t"Data\\\\", "Graphics\\\\", "Audio\\\\", "Data/", "Graphics/", "Audio/",
\t};

\tfor (uint32_t candLen = 6; candLen <= 120 && 4 + candLen + 4 <= sampleLen; ++candLen) {
\t\tuint32_t k0 = rawLen ^ candLen;
\t\tuint32_t m = k0;
\t\tadvanceMagic(m);
\t\tchar dec[128];
\t\tbool ok = true;
\t\tfor (uint32_t i = 0; i < candLen; ++i) {
\t\t\tdec[i] = (char)(sample[4 + i] ^ (advanceMagic(m) & 0xFF));
\t\t\tif (!isValidPathChar((unsigned char)dec[i])) {
\t\t\t\tok = false;
\t\t\t\tbreak;
\t\t\t}
\t\t}
\t\tif (!ok)
\t\t\tcontinue;
\t\tbool prefixHit = false;
\t\tfor (const char *pfx : kPrefixes) {
\t\t\tsize_t plen = strlen(pfx);
\t\t\tif (candLen > plen && memcmp(dec, pfx, plen) == 0) {
\t\t\t\tprefixHit = true;
\t\t\t\tbreak;
\t\t\t}
\t\t}
\t\tif (!prefixHit)
\t\t\tcontinue;
\t\tuint32_t rawSz = ((uint32_t)sample[4 + candLen]) | ((uint32_t)sample[5 + candLen] << 8) |
\t\t                 ((uint32_t)sample[6 + candLen] << 16) | ((uint32_t)sample[7 + candLen] << 24);
\t\tuint32_t sz = rawSz ^ advanceMagic(m);
\t\tif (8 + 4 + (int64_t)candLen + 4 + (int64_t)sz > bio.fileLen)
\t\t\tcontinue;
\t\tif (tryParseV1(bio, k0, out)) {
\t\t\trecovered = k0;
\t\t\treturn true;
\t\t}
\t}
\treturn false;
}
} // namespace retrom_rgssad

static void*
RGSS_openArchive(PHYSFS_Io *io, const char *, int forWrite, int *claimed)
{
\tif (forWrite)
\t\treturn NULL;

\t/* Version 1 */
\tif (!verifyHeader(io, 1))
\t\treturn NULL;
\telse
\t\t*claimed = 1;

\tRGSS_archiveData *data = new RGSS_archiveData;
\tdata->archiveIo = io;

\tint64_t fileLen = io->length(io);
\tif (fileLen > 8) {
\t\tretrom_rgssad::BufferedIo bio(io, fileLen);
\t\tif (retrom_rgssad::tryParseV1(bio, RGSS_MAGIC, data))
\t\t\treturn data;
\t\tuint32_t recovered = 0;
\t\tif (retrom_rgssad::recoverAndParseV1(bio, data, recovered))
\t\t\treturn data;
\t\tdata->entryHash.clear();
\t\tdata->dirHash.clear();
\t}

\t/* Fallback to legacy lenient loop if length is unavailable */
\tio->seek(io, 8);
\tuint32_t magic = RGSS_MAGIC;
\tBoostSet<std::string> &topLevel = data->dirHash[""];

\twhile (true)
\t{
\t\tuint32_t nameLen;

\t\tif (!readUint32(io, nameLen))
\t\t\tbreak;

\t\tnameLen ^= advanceMagic(magic);
\t\tif (nameLen >= 512)
\t\t\tbreak;

\t\tstatic char nameBuf[512];
\t\tfor (uint32_t i = 0; i < nameLen; ++i)
\t\t{
\t\t\tchar c;
\t\t\tio->read(io, &c, 1);
\t\t\tnameBuf[i] = c ^ (advanceMagic(magic) & 0xFF);
\t\t\tif (nameBuf[i] == '\\\\')
\t\t\t\tnameBuf[i] = '/';
\t\t}

\t\tnameBuf[nameLen] = '\\0';

\t\tuint32_t entrySize;
\t\treadUint32(io, entrySize);
\t\tentrySize ^= advanceMagic(magic);

\t\tRGSS_entryData entry;
\t\tentry.offset = io->tell(io);
\t\tentry.size = entrySize;
\t\tentry.startMagic = magic;

\t\tdata->entryHash.insert(nameBuf, entry);
\t\tprocessDirectories(data, topLevel, nameBuf, nameLen);

\t\tio->seek(io, entry.offset + entry.size);
\t}

\treturn data;
}'''

RGSS3_OLD = (
    "\t/* Version 3 */\n"
    "\tif (!verifyHeader(io, 3))\n"
    "\t\treturn NULL;\n"
    "\telse\n"
    "\t\t*claimed = 1;\n"
    "\n"
    "\tuint32_t baseMagic;\n"
    "\n"
    "\tif (!readUint32(io, baseMagic))\n"
    "\t\treturn NULL;\n"
    "\n"
    "\tbaseMagic = (baseMagic * 9) + 3;\n"
)
RGSS3_NEW = (
    "\t/* Version 3 (standard RGSSAD\\0\\3 or Fux2Pack variant) */\n"
    "\tchar header[8];\n"
    "\tif (!IO_READ(io, header, sizeof(header)))\n"
    "\t\treturn NULL;\n"
    "\n"
    '\tconst bool isFux2Pack = (memcmp(header, "Fux2Pack", 8) == 0);\n'
    '\tconst bool isRgss3 = (memcmp(header, "RGSSAD\\0\\3", 8) == 0);\n'
    "\tif (!isFux2Pack && !isRgss3)\n"
    "\t\treturn NULL;\n"
    "\t*claimed = 1;\n"
    "\n"
    "\tuint32_t baseMagic;\n"
    "\n"
    "\tif (!readUint32(io, baseMagic))\n"
    "\t\treturn NULL;\n"
    "\n"
    "\tif (!isFux2Pack)\n"
    "\t\tbaseMagic = (baseMagic * 9) + 3;\n"
)

CONFIG_INC_OLD = "#include <vector>\n"
CONFIG_INC_NEW = "#include <sstream>\n#include <vector>\n"

CONFIG_INI_HELPER = r'''namespace retrom_ini {
static std::string decode_utf16_or_raw(const std::string &raw) {
    if (raw.size() >= 3 &&
        (uint8_t)raw[0] == 0xEF && (uint8_t)raw[1] == 0xBB && (uint8_t)raw[2] == 0xBF) {
        return raw.substr(3);
    }
    const bool is_le = raw.size() >= 2 && (uint8_t)raw[0] == 0xFF && (uint8_t)raw[1] == 0xFE;
    const bool is_be = raw.size() >= 2 && (uint8_t)raw[0] == 0xFE && (uint8_t)raw[1] == 0xFF;
    if (!is_le && !is_be) {
        return raw;
    }
    std::string out;
    out.reserve(raw.size() / 2);
    auto append_utf8 = [&](uint32_t cp) {
        if (cp <= 0x7F) {
            out.push_back((char)cp);
        } else if (cp <= 0x7FF) {
            out.push_back((char)(0xC0 | (cp >> 6)));
            out.push_back((char)(0x80 | (cp & 0x3F)));
        } else if (cp <= 0xFFFF) {
            out.push_back((char)(0xE0 | (cp >> 12)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back((char)(0x80 | (cp & 0x3F)));
        } else if (cp <= 0x10FFFF) {
            out.push_back((char)(0xF0 | (cp >> 18)));
            out.push_back((char)(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back((char)(0x80 | (cp & 0x3F)));
        }
    };
    for (size_t i = 2; i + 1 < raw.size(); i += 2) {
        uint16_t u = is_le
            ? (uint16_t)((uint8_t)raw[i] | ((uint16_t)(uint8_t)raw[i + 1] << 8))
            : (uint16_t)(((uint16_t)(uint8_t)raw[i] << 8) | (uint8_t)raw[i + 1]);
        uint32_t cp = u;
        if (u >= 0xD800 && u <= 0xDBFF && i + 3 < raw.size()) {
            uint16_t low = is_le
                ? (uint16_t)((uint8_t)raw[i + 2] | ((uint16_t)(uint8_t)raw[i + 3] << 8))
                : (uint16_t)(((uint16_t)(uint8_t)raw[i + 2] << 8) | (uint8_t)raw[i + 3]);
            if (low >= 0xDC00 && low <= 0xDFFF) {
                cp = 0x10000 + (((uint32_t)(u - 0xD800) << 10) | (uint32_t)(low - 0xDC00));
                i += 2;
            }
        }
        append_utf8(cp);
    }
    return out;
}
} // namespace retrom_ini

'''

CONFIG_INI_OLD = (
    "#ifdef MKXPZ_RETRO\n"
    "        PHYSFSRWBuf buf(iniFile);\n"
    "        std::istream stream(&buf);\n"
    "        if (ic.load(stream))\n"
    "#else\n"
)
CONFIG_INI_NEW = (
    "#ifdef MKXPZ_RETRO\n"
    "        PHYSFSRWBuf buf(iniFile);\n"
    "        std::istream rawStream(&buf);\n"
    "        std::string rawIni((std::istreambuf_iterator<char>(rawStream)), std::istreambuf_iterator<char>());\n"
    "        std::istringstream stream(retrom_ini::decode_utf16_or_raw(rawIni));\n"
    "        if (ic.load(stream))\n"
    "#else\n"
)

WIN32_OLD = (
    "\t\tif TOLERATE_ERRORS\n"
    '\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}") if !@called\n'
    "\t\t\t@called = true\n"
    "\t\t\treturn 0\n"
)
WIN32_NEW = (
    "\t\tif TOLERATE_ERRORS\n"
    "\t\t\tif frozen?\n"
    "\t\t\t\t@@frozen_called ||= {}\n"
    "\t\t\t\tkey = [@dll, @func]\n"
    "\t\t\t\tunless @@frozen_called[key]\n"
    '\t\t\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}")\n'
    "\t\t\t\t\t@@frozen_called[key] = true\n"
    "\t\t\t\tend\n"
    "\t\t\telse\n"
    '\t\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}") if !@called\n'
    "\t\t\t\t@called = true\n"
    "\t\t\tend\n"
    "\t\t\treturn 0\n"
)


def patch_binding(source: str) -> str:
    if (
        source.count(BINDING_INC_ANCHOR) != 1
        or source.count(ANCHOR) != 1
        or source.count(TOP_SELF_OLD) != 1
        or source.count(SCRIPT_DECODE_OLD) != 1
        or source.count(WIN32_CLASS_ANCHOR) != 1
        or source.count(WIN32_CALL_ANCHOR) != 1
        or source.count(PRELOAD_LOOP_ANCHOR) != 1
        or "Fixnum = Integer" in source
        or "namespace retrom_rijndael" in source
        or "namespace retrom_hash" in source
        or "namespace retrom_tktk" in source
        or "__retrom_bo" in source
        or "retrom_strip_ruby18_magic_coding" in source
    ):
        raise ValueError("MKXP_RUBY_COMPAT_SOURCE_INVALID")
    source = source.replace(BINDING_INC_ANCHOR, BINDING_INC_ANCHOR + BINDING_INC_EXTRA, 1)
    source = source.replace(WIN32_CALL_ANCHOR, RIJNDAEL_CPP + RUBY18_MAGIC_CODING_HELPER + WIN32_CALL_ANCHOR, 1)
    source = source.replace(TOP_SELF_OLD, TOP_SELF_NEW, 1)
    source = source.replace(ANCHOR, ANCHOR + COMPATIBILITY, 1)
    source = source.replace(WIN32_CLASS_ANCHOR, WIN32_CLASS_ANCHOR + WIN32_CLASS_EXTRA, 1)
    source = source.replace(SCRIPT_DECODE_OLD, SCRIPT_DECODE_NEW, 1)
    source = source.replace(PRELOAD_LOOP_ANCHOR, PRELOAD_LOOP_ANCHOR + RGSS12_HIDE_BASICOBJECT, 1)
    return source


def patch_win32_wrap(source: str) -> str:
    if (
        source.count(WIN32_IMPL_ANCHOR) != 1
        or source.count(WIN32_USER32_OLD) != 1
        or source.count(WIN32_DLL_OLD) != 1
        or source.count(WIN32_OLD) != 1
        or "module Wfcrypt" in source
        or "module Wfgallery" in source
        or "module Tktk_bitmap" in source
        or "module Steam_api" in source
        or "module Backgroundrunning" in source
        or "module Kernel32" in source
        or "class SystemParametersInfo" in source
        or "@@frozen_called" in source
    ):
        raise ValueError("MKXP_WIN32_WRAP_SOURCE_INVALID")
    objspace_preamble = "begin\n\trequire 'objspace'\nrescue LoadError\nend\n"
    source = source.replace(WIN32_IMPL_ANCHOR, objspace_preamble + WFCRYPT_IMPL, 1)
    source = source.replace(WIN32_USER32_OLD, WIN32_USER32_NEW, 1)
    source = source.replace(WIN32_DLL_OLD, WIN32_DLL_NEW, 1)
    source = source.replace(WIN32_OLD, WIN32_NEW, 1)
    return source


def patch_rgssad(source: str) -> str:
    if (
        source.count(RGSS1_OPEN_OLD) != 1
        or source.count(RGSS3_OLD) != 1
        or "namespace retrom_rgssad" in source
        or "isFux2Pack" in source
    ):
        raise ValueError("MKXP_RGSSAD_SOURCE_INVALID")
    source = source.replace(RGSS1_OPEN_OLD, RGSS1_OPEN_NEW, 1)
    return source.replace(RGSS3_OLD, RGSS3_NEW, 1)


def patch_config(source: str) -> str:
    if (
        source.count(CONFIG_INC_OLD) != 1
        or source.count(CONFIG_INI_OLD) != 1
        or source.count("void Config::readGameINI() {") != 1
        or "namespace retrom_ini" in source
    ):
        raise ValueError("MKXP_CONFIG_SOURCE_INVALID")
    source = source.replace(CONFIG_INC_OLD, CONFIG_INC_NEW, 1)
    source = source.replace("void Config::readGameINI() {", CONFIG_INI_HELPER + "void Config::readGameINI() {", 1)
    source = source.replace(CONFIG_INI_OLD, CONFIG_INI_NEW, 1)
    return source


def patch_filesystem(source: str) -> str:
    if (
        source.count(FS_DIR_CACHE_OLD) != 1
        or FS_DIR_CACHE_NEW in source
        or source.count(FS_WRITE_PARENT_OLD) != 1
        or FS_WRITE_PARENT_NEW in source
        or source.count(FS_ROOT_FONT_OLD) != 1
        or FS_ROOT_FONT_NEW in source
    ):
        raise ValueError("MKXP_FILESYSTEM_SOURCE_INVALID")
    source = source.replace(FS_DIR_CACHE_OLD, FS_DIR_CACHE_NEW, 1)
    source = source.replace(FS_WRITE_PARENT_OLD, FS_WRITE_PARENT_NEW, 1)
    source = source.replace(FS_ROOT_FONT_OLD, FS_ROOT_FONT_NEW, 1)
    return source


def patch_wasi(source: str) -> str:
    if source.count(WASI_JOIN_OLD) != 1 or "mkxp_retro::fs->desensitize" in source:
        raise ValueError("MKXP_WASI_SOURCE_INVALID")
    return source.replace(WASI_JOIN_OLD, WASI_JOIN_NEW, 1)


def patch_preload_archive(archive: Path) -> None:
    if not archive.is_file():
        raise ValueError("MKXP_WIN32_WRAP_ARCHIVE_MISSING")
    entries: list[tuple[str, bytes, int]] = []
    found = False
    with zipfile.ZipFile(archive, "r") as zin:
        for info in sorted(zin.infolist(), key=lambda item: item.filename):
            data = zin.read(info.filename)
            if info.filename == "win32_wrap.rb":
                found = True
                data = patch_win32_wrap(data.decode("utf-8")).encode("utf-8")
            entries.append((info.filename, data, info.compress_type))
    if not found:
        raise ValueError("MKXP_WIN32_WRAP_ARCHIVE_INVALID")
    temporary = archive.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporary, "w") as zout:
        for filename, data, compress_type in entries:
            info = zipfile.ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = compress_type
            info.external_attr = 0o644 << 16
            zout.writestr(info, data)
    temporary.replace(archive)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    root = parser.parse_args().source
    binding = root / "mkxp-z/binding-sandbox/binding-sandbox.cpp"
    binding.write_text(patch_binding(binding.read_text()), encoding="utf-8")
    filesystem = root / "mkxp-z/src/filesystem/filesystem.cpp"
    filesystem.write_text(patch_filesystem(filesystem.read_text()), encoding="utf-8")
    wasi = root / "mkxp-z/binding-sandbox/wasi.cpp"
    wasi.write_text(patch_wasi(wasi.read_text()), encoding="utf-8")
    rgssad = root / "mkxp-z/src/crypto/rgssad.cpp"
    rgssad.write_text(patch_rgssad(rgssad.read_text()), encoding="utf-8")
    config = root / "mkxp-z/src/config.cpp"
    config.write_text(patch_config(config.read_text()), encoding="utf-8")
    preload = root / "mkxp-z/libretro/build/libretro-stage1/preload.zip"
    patch_preload_archive(preload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Restore legacy Ruby RGSS compatibility APIs, frozen Win32API tolerance, and native Rijndael wfcrypt."""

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

WIN32_CLASS_ANCHOR = '        SANDBOX_AWAIT(rb_define_alias, win32api_class, "Call", "call");\n'
WIN32_CLASS_EXTRA = (
    '        SANDBOX_AWAIT(rb_define_singleton_method, win32api_class, "_mkxp_rijndael_cbc", '
    '(VALUE (*)(ANYARGS))win32api_rijndael_cbc, -1);\n'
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
    "\t\tfunc_str = func.to_s.dup\n"
    "\t\tfunc = func_str.empty? ? \"\" : kappatalize(func_str)\n"
    "\n"
    "\t\tif (!System.is_windows? or !NATIVE_ON_WINDOWS) && dll =~ /\\A[A-Z][A-Za-z0-9_]*\\z/ && func =~ /\\A[A-Z][A-Za-z0-9_]*\\z/\n"
    "\t\t\tif Win32API_Impl.const_defined?(dll, false)\n"
    "\t\t\t\tdll_impl = Win32API_Impl.const_get(dll, false)\n"
    "\t\t\t\tif dll_impl.const_defined?(func, false)\n"
    "\t\t\t\t\t@mkxp_wrap_impl = dll_impl.const_get(func, false).new\n"
    "\t\t\t\t\treturn\n"
    "\t\t\t\tend\n"
    "\t\t\tend\n"
    "\t\tend\n"
)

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
        source.count(ANCHOR) != 1
        or source.count(WIN32_CLASS_ANCHOR) != 1
        or source.count(WIN32_CALL_ANCHOR) != 1
        or "Fixnum = Integer" in source
        or "namespace retrom_rijndael" in source
    ):
        raise ValueError("MKXP_RUBY_COMPAT_SOURCE_INVALID")
    source = source.replace(WIN32_CALL_ANCHOR, RIJNDAEL_CPP + WIN32_CALL_ANCHOR, 1)
    source = source.replace(ANCHOR, ANCHOR + COMPATIBILITY, 1)
    source = source.replace(WIN32_CLASS_ANCHOR, WIN32_CLASS_ANCHOR + WIN32_CLASS_EXTRA, 1)
    return source


def patch_win32_wrap(source: str) -> str:
    if (
        source.count(WIN32_IMPL_ANCHOR) != 1
        or source.count(WIN32_USER32_OLD) != 1
        or source.count(WIN32_DLL_OLD) != 1
        or source.count(WIN32_OLD) != 1
        or "module Wfcrypt" in source
        or "module Kernel32" in source
        or "class SystemParametersInfo" in source
        or "@@frozen_called" in source
    ):
        raise ValueError("MKXP_WIN32_WRAP_SOURCE_INVALID")
    source = source.replace(WIN32_IMPL_ANCHOR, WFCRYPT_IMPL, 1)
    source = source.replace(WIN32_USER32_OLD, WIN32_USER32_NEW, 1)
    source = source.replace(WIN32_DLL_OLD, WIN32_DLL_NEW, 1)
    source = source.replace(WIN32_OLD, WIN32_NEW, 1)
    return source


def patch_rgssad(source: str) -> str:
    if source.count(RGSS3_OLD) != 1 or "isFux2Pack" in source:
        raise ValueError("MKXP_RGSSAD_SOURCE_INVALID")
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
    ):
        raise ValueError("MKXP_FILESYSTEM_SOURCE_INVALID")
    source = source.replace(FS_DIR_CACHE_OLD, FS_DIR_CACHE_NEW, 1)
    source = source.replace(FS_WRITE_PARENT_OLD, FS_WRITE_PARENT_NEW, 1)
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

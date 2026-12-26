#!/usr/bin/env python3
"""Install the host-independent RTXTTHK1 C++ dictionary and RGSS1/2/3 Ruby translation hooks into mkxp-z."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil


def replace_exact(source: str, old: str, new: str) -> str:
    if source.count(old) != 1 or new in source:
        raise ValueError("MKXP_TEXT_HOOK_SOURCE_INVALID")
    return source.replace(old, new)


def ruby_byte_array(script_bytes: bytes) -> str:
    rows = []
    data = list(script_bytes) + [0]
    for offset in range(0, len(data), 16):
        chunk = ", ".join(f"0x{byte:02x}" for byte in data[offset:offset + 16])
        rows.append("    " + chunk)
    return "static const unsigned char mkxp_text_hook_ruby_bytes[] = {\n" + ",\n".join(rows) + "\n};\n"


def patch_src_meson(source: str) -> str:
    return replace_exact(
        source,
        "    'util/iniconfig.cpp',\n",
        "    'util/iniconfig.cpp',\n"
        "    'util/retrom-text-hook.cpp',\n",
    )


def patch_core_cpp(source: str) -> str:
    source = replace_exact(
        source,
        '#include "sharedstate.h"\n',
        '#include "sharedstate.h"\n'
        '#include "retrom-text-hook.h"\n',
    )
    source = replace_exact(
        source,
        "    conf.reset();\n\n    fs.reset();\n",
        "    conf.reset();\n\n    fs.reset();\n\n    retrom_text_hook::reset();\n",
    )
    return replace_exact(
        source,
        "    mkxp_retro::sandbox.emplace(*conf);\n"
        "    Font::initDefaultDynAttribs();\n",
        "    retrom_text_hook::init_from_env();\n"
        "    mkxp_retro::sandbox.emplace(*conf);\n"
        "    Font::initDefaultDynAttribs();\n",
    )


TEXT_HOOK_BINDING_FUNCS = r'''
static VALUE retrom_text_hook_rb_active(VALUE self) {
    return SANDBOX_BOOL_TO_VALUE(retrom_text_hook::is_active());
}

static VALUE retrom_text_hook_rb_font_priority(VALUE self) {
    return SANDBOX_BOOL_TO_VALUE(retrom_text_hook::font_priority());
}

static VALUE retrom_text_hook_rb_rgss_version(VALUE self) {
    return sb()->bind<struct rb_ll2inum>()()((int64_t)rgssVer);
}

static VALUE retrom_text_hook_rb_translate(VALUE self, VALUE str) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<wasm_ptr_t, wasm_size_t, VALUE, int32_t, int32_t, int32_t> slots;

        VALUE operator()(VALUE self, VALUE str) {
            BOOST_ASIO_CORO_REENTER (this) {
                if (!retrom_text_hook::is_active()) {
                    return str;
                }
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, str, sb()->rb_cString());
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) {
                    return str;
                }
                SANDBOX_AWAIT_S(1, get_bytesize, str);
                if (SANDBOX_SLOT(1) == 0) {
                    return str;
                }
                SANDBOX_AWAIT_S(3, rb_enc_get_index, str);
                SANDBOX_AWAIT_S(4, rb_ascii8bit_encindex);
                SANDBOX_AWAIT_S(5, rb_utf8_encindex);
                SANDBOX_AWAIT_S(0, rb_string_value_ptr, &str);
                {
                    const struct sandbox_str_guard raw = sb()->str(SANDBOX_SLOT(0), SANDBOX_SLOT(1));
                    const char *ptr = (const char *)raw;
                    const size_t len = (size_t)SANDBOX_SLOT(1);
                    if (std::memchr(ptr, '\0', len) != nullptr) {
                        return str;
                    }
                    sb().convert_string_buffer.clear();
                    if (!retrom_text_hook::translate_text(std::string(ptr, len), sb().convert_string_buffer)) {
                        return str;
                    }
                }
                SANDBOX_AWAIT_S(2, mkxp_str_new, sb().convert_string_buffer.c_str(), (wasm_ssize_t)sb().convert_string_buffer.size());
                sb().convert_string_buffer.clear();
                if (SANDBOX_SLOT(3) == SANDBOX_SLOT(4) || SANDBOX_SLOT(3) == SANDBOX_SLOT(5)) {
                    SANDBOX_AWAIT(rb_enc_associate_index, SANDBOX_SLOT(2), SANDBOX_SLOT(3));
                }
                return SANDBOX_SLOT(2);
            }

            return str;
        }

        void end() noexcept {
            sb().convert_string_buffer.clear();
        }
    };

    return sb()->bind<struct coro>()()(self, str);
}

static VALUE retrom_text_hook_rb_translate_speaker(VALUE self, VALUE str) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<wasm_ptr_t, wasm_size_t, VALUE, int32_t, int32_t, int32_t> slots;

        VALUE operator()(VALUE self, VALUE str) {
            BOOST_ASIO_CORO_REENTER (this) {
                if (!retrom_text_hook::is_active()) {
                    return str;
                }
                SANDBOX_AWAIT_S(2, rb_obj_is_kind_of, str, sb()->rb_cString());
                if (!SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(2))) {
                    return str;
                }
                SANDBOX_AWAIT_S(1, get_bytesize, str);
                if (SANDBOX_SLOT(1) == 0) {
                    return str;
                }
                SANDBOX_AWAIT_S(3, rb_enc_get_index, str);
                SANDBOX_AWAIT_S(4, rb_ascii8bit_encindex);
                SANDBOX_AWAIT_S(5, rb_utf8_encindex);
                SANDBOX_AWAIT_S(0, rb_string_value_ptr, &str);
                {
                    const struct sandbox_str_guard raw = sb()->str(SANDBOX_SLOT(0), SANDBOX_SLOT(1));
                    const char *ptr = (const char *)raw;
                    const size_t len = (size_t)SANDBOX_SLOT(1);
                    if (std::memchr(ptr, '\0', len) != nullptr) {
                        return str;
                    }
                    sb().convert_string_buffer.clear();
                    if (!retrom_text_hook::translate_speaker(std::string(ptr, len), sb().convert_string_buffer)) {
                        return str;
                    }
                }
                SANDBOX_AWAIT_S(2, mkxp_str_new, sb().convert_string_buffer.c_str(), (wasm_ssize_t)sb().convert_string_buffer.size());
                sb().convert_string_buffer.clear();
                if (SANDBOX_SLOT(3) == SANDBOX_SLOT(4) || SANDBOX_SLOT(3) == SANDBOX_SLOT(5)) {
                    SANDBOX_AWAIT(rb_enc_associate_index, SANDBOX_SLOT(2), SANDBOX_SLOT(3));
                }
                return SANDBOX_SLOT(2);
            }

            return str;
        }

        void end() noexcept {
            sb().convert_string_buffer.clear();
        }
    };

    return sb()->bind<struct coro>()()(self, str);
}

static VALUE retrom_text_hook_rb_translate_id(VALUE self, VALUE file, VALUE id, VALUE fallback) {
    struct coro : boost::asio::coroutine {
        typedef decl_slots<
            wasm_ptr_t, wasm_size_t,
            wasm_ptr_t, wasm_size_t,
            wasm_ptr_t, wasm_size_t,
            VALUE, int32_t, int32_t, int32_t, uint8_t
        > slots;

        VALUE operator()(VALUE self, VALUE file, VALUE id, VALUE fallback) {
            BOOST_ASIO_CORO_REENTER (this) {
                if (!retrom_text_hook::is_active()) {
                    return fallback;
                }
                SANDBOX_SLOT(0) = 0;
                SANDBOX_SLOT(1) = 0;
                SANDBOX_SLOT(2) = 0;
                SANDBOX_SLOT(3) = 0;
                SANDBOX_SLOT(4) = 0;
                SANDBOX_SLOT(5) = 0;
                SANDBOX_SLOT(7) = -1;
                SANDBOX_SLOT(10) = 0;

                SANDBOX_AWAIT_S(6, rb_obj_is_kind_of, file, sb()->rb_cString());
                if (SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(6))) {
                    SANDBOX_AWAIT_S(1, get_bytesize, file);
                }
                SANDBOX_AWAIT_S(6, rb_obj_is_kind_of, id, sb()->rb_cString());
                if (SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(6))) {
                    SANDBOX_AWAIT_S(3, get_bytesize, id);
                }
                SANDBOX_AWAIT_S(6, rb_obj_is_kind_of, fallback, sb()->rb_cString());
                if (SANDBOX_VALUE_TO_BOOL(SANDBOX_SLOT(6))) {
                    SANDBOX_SLOT(10) = 1;
                    SANDBOX_AWAIT_S(5, get_bytesize, fallback);
                    SANDBOX_AWAIT_S(7, rb_enc_get_index, fallback);
                }
                SANDBOX_AWAIT_S(8, rb_ascii8bit_encindex);
                SANDBOX_AWAIT_S(9, rb_utf8_encindex);

                if (SANDBOX_SLOT(1) > 0) {
                    SANDBOX_AWAIT_S(0, rb_string_value_ptr, &file);
                }
                if (SANDBOX_SLOT(3) > 0) {
                    SANDBOX_AWAIT_S(2, rb_string_value_ptr, &id);
                }
                if (SANDBOX_SLOT(5) > 0) {
                    SANDBOX_AWAIT_S(4, rb_string_value_ptr, &fallback);
                }
                {
                    std::string file_str;
                    if (SANDBOX_SLOT(1) > 0) {
                        const struct sandbox_str_guard raw = sb()->str(SANDBOX_SLOT(0), SANDBOX_SLOT(1));
                        const char *ptr = (const char *)raw;
                        const size_t len = (size_t)SANDBOX_SLOT(1);
                        if (std::memchr(ptr, '\0', len) == nullptr) {
                            file_str.assign(ptr, len);
                        }
                    }
                    std::string id_str;
                    if (SANDBOX_SLOT(3) > 0) {
                        const struct sandbox_str_guard raw = sb()->str(SANDBOX_SLOT(2), SANDBOX_SLOT(3));
                        const char *ptr = (const char *)raw;
                        const size_t len = (size_t)SANDBOX_SLOT(3);
                        if (std::memchr(ptr, '\0', len) == nullptr) {
                            id_str.assign(ptr, len);
                        }
                    }
                    std::string fb_str;
                    if (SANDBOX_SLOT(5) > 0) {
                        const struct sandbox_str_guard raw = sb()->str(SANDBOX_SLOT(4), SANDBOX_SLOT(5));
                        const char *ptr = (const char *)raw;
                        const size_t len = (size_t)SANDBOX_SLOT(5);
                        if (std::memchr(ptr, '\0', len) != nullptr) {
                            return fallback;
                        }
                        fb_str.assign(ptr, len);
                    }
                    sb().convert_string_buffer.clear();
                    if (!retrom_text_hook::translate_id(file_str, id_str, fb_str, sb().convert_string_buffer)) {
                        return fallback;
                    }
                }
                SANDBOX_AWAIT_S(6, mkxp_str_new, sb().convert_string_buffer.c_str(), (wasm_ssize_t)sb().convert_string_buffer.size());
                sb().convert_string_buffer.clear();
                if (SANDBOX_SLOT(10) && (SANDBOX_SLOT(7) == SANDBOX_SLOT(8) || SANDBOX_SLOT(7) == SANDBOX_SLOT(9))) {
                    SANDBOX_AWAIT(rb_enc_associate_index, SANDBOX_SLOT(6), SANDBOX_SLOT(7));
                }
                return SANDBOX_SLOT(6);
            }

            return fallback;
        }

        void end() noexcept {
            sb().convert_string_buffer.clear();
        }
    };

    return sb()->bind<struct coro>()()(self, file, id, fallback);
}
'''


def patch_binding_sandbox_cpp(source: str, script_bytes: bytes) -> str:
    source = replace_exact(
        source,
        '#include "windowvx-binding.h"\n',
        '#include "windowvx-binding.h"\n'
        '#include <cstring>\n'
        '#include "retrom-text-hook.h"\n',
    )
    source = replace_exact(
        source,
        "static VALUE win32api_initialize(int32_t argc, wasm_ptr_t argv, VALUE self) {\n",
        ruby_byte_array(script_bytes)
        + TEXT_HOOK_BINDING_FUNCS
        + "\nstatic VALUE win32api_initialize(int32_t argc, wasm_ptr_t argv, VALUE self) {\n",
    )
    source = replace_exact(
        source,
        '        SANDBOX_AWAIT(rb_gv_set, "MKXP", SANDBOX_TRUE);\n',
        '        SANDBOX_AWAIT(rb_gv_set, "MKXP", SANDBOX_TRUE);\n\n'
        '        SANDBOX_AWAIT_S(0, rb_define_module, "RetromTextHook");\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "active?", (VALUE (*)(ANYARGS))retrom_text_hook_rb_active, 0);\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "font_priority?", (VALUE (*)(ANYARGS))retrom_text_hook_rb_font_priority, 0);\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "rgss_version", (VALUE (*)(ANYARGS))retrom_text_hook_rb_rgss_version, 0);\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "translate", (VALUE (*)(ANYARGS))retrom_text_hook_rb_translate, 1);\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "translate_speaker", (VALUE (*)(ANYARGS))retrom_text_hook_rb_translate_speaker, 1);\n'
        '        SANDBOX_AWAIT(rb_define_module_function, SANDBOX_SLOT(0), "translate_id", (VALUE (*)(ANYARGS))retrom_text_hook_rb_translate_id, 3);\n',
    )
    script_loop_anchor = (
        "        while (true) {\n"
        "            for (SANDBOX_SLOT(9) = SANDBOX_UNDEF, SANDBOX_SLOT(3) = 0; SANDBOX_SLOT(9) == SANDBOX_UNDEF && SANDBOX_SLOT(3) < SANDBOX_SLOT(2); ++SANDBOX_SLOT(3)) {\n"
    )
    hook_eval = (
        "        if (retrom_text_hook::is_active()) {\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "            sb().disable_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "            SANDBOX_AWAIT(rb_eval_string, (const char *)mkxp_text_hook_ruby_bytes);\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "            sb().reset_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "        }\n\n"
    )
    return replace_exact(source, script_loop_anchor, hook_eval + script_loop_anchor)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    recipe = Path(__file__).resolve().parent
    root = args.source / "mkxp-z"
    util_dir = root / "src/util"
    for name in ("retrom-text-hook.h", "retrom-text-hook.cpp"):
        shutil.copyfile(recipe / name, util_dir / name)
    script_bytes = (recipe / "text-hook.rb").read_bytes()
    targets = (
        ("src/meson.build", patch_src_meson),
        ("src/core.cpp", patch_core_cpp),
        ("binding-sandbox/binding-sandbox.cpp", lambda src: patch_binding_sandbox_cpp(src, script_bytes)),
    )
    for relative, patcher in targets:
        path = root / relative
        path.write_text(patcher(path.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

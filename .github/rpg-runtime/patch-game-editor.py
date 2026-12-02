#!/usr/bin/env python3
"""Install the host-independent RGSS live game editor bridge into mkxp-z."""

from __future__ import annotations

import argparse
from pathlib import Path


def replace_exact(source: str, old: str, new: str) -> str:
    if source.count(old) != 1 or new in source:
        raise ValueError("MKXP_GAME_EDITOR_SOURCE_INVALID")
    return source.replace(old, new)


def ruby_byte_array(script_bytes: bytes) -> str:
    rows = []
    data = list(script_bytes) + [0]
    for offset in range(0, len(data), 16):
        chunk = ", ".join(f"0x{byte:02x}" for byte in data[offset:offset + 16])
        rows.append("    " + chunk)
    return "static const unsigned char mkxp_game_editor_ruby_bytes[] = {\n" + ",\n".join(rows) + "\n};\n"


def patch_sandbox_h(source: str) -> str:
    return replace_exact(
        source,
        "        bool transitioning;\n",
        "        bool transitioning;\n"
        "        bool at_editor_safepoint;\n"
        "        bool in_editor_call;\n",
    )


def patch_sandbox_cpp(source: str) -> str:
    return replace_exact(
        source,
        "trans_map(nullptr), transitioning(false) {",
        "trans_map(nullptr), transitioning(false), at_editor_safepoint(false), in_editor_call(false) {",
    )


def patch_binding_util_h(source: str) -> str:
    old_yield = (
        "#define SANDBOX_YIELD \\\n"
        "    do { \\\n"
        "        using namespace ::mkxp_sandbox; \\\n"
        "        SANDBOX_AWAIT(mkxp_sandbox_pump_threads); \\\n"
        "        sb()._begin_yield(); \\\n"
        "        BOOST_ASIO_CORO_YIELD; \\\n"
        "        sb()._end_yield(); \\\n"
        "        if (!sb().cheats.empty()) { \\\n"
        "            SANDBOX_AWAIT(_sandbox_yield_run_cheat); \\\n"
        "        } else { \\\n"
        "            break; \\\n"
        "        } \\\n"
        "    } while (1)\n"
    )
    new_yield = (
        "#define SANDBOX_YIELD \\\n"
        "    do { \\\n"
        "        using namespace ::mkxp_sandbox; \\\n"
        "        SANDBOX_AWAIT(mkxp_sandbox_pump_threads); \\\n"
        "        if (sb().in_editor_call) { \\\n"
        "            sb()._begin_yield(); \\\n"
        "            BOOST_ASIO_CORO_YIELD; \\\n"
        "            sb()._end_yield(); \\\n"
        "            break; \\\n"
        "        } \\\n"
        "        do { \\\n"
        "            sb().at_editor_safepoint = true; \\\n"
        "            sb()._begin_yield(); \\\n"
        "            BOOST_ASIO_CORO_YIELD; \\\n"
        "            sb()._end_yield(); \\\n"
        "            sb().at_editor_safepoint = false; \\\n"
        "            if (mkxp_editor_has_pending()) { \\\n"
        "                SANDBOX_AWAIT(_sandbox_yield_run_editor); \\\n"
        "                continue; \\\n"
        "            } \\\n"
        "            break; \\\n"
        "        } while (1); \\\n"
        "        if (!sb().cheats.empty()) { \\\n"
        "            SANDBOX_AWAIT(_sandbox_yield_run_cheat); \\\n"
        "        } else { \\\n"
        "            break; \\\n"
        "        } \\\n"
        "    } while (1)\n"
    )
    source = replace_exact(source, old_yield, new_yield)
    old_decl = (
        "    struct _sandbox_yield_run_cheat : boost::asio::coroutine {\n"
        "        typedef decl_slots<VALUE, VALUE, wasm_size_t> slots;\n"
        "        void operator()();\n"
        "        void end() noexcept;\n"
        "    };\n"
    )
    new_decl = (
        old_decl
        + "\n"
        + "    bool mkxp_editor_has_pending() noexcept;\n"
        + "\n"
        + "    struct _sandbox_yield_run_editor : boost::asio::coroutine {\n"
        + "        typedef decl_slots<VALUE, wasm_ptr_t, wasm_size_t> slots;\n"
        + "        uint32_t claimed_seq = 0;\n"
        + "        void operator()();\n"
        + "        void end() noexcept;\n"
        + "    };\n"
    )
    return replace_exact(source, old_decl, new_decl)


def patch_binding_util_cpp(source: str, script_bytes: bytes) -> str:
    anchor = (
        "void _sandbox_yield_run_cheat::end() noexcept {\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "    sb().reset_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "    sb().cheats.clear();\n"
        "}\n"
    )
    addition = (
        "\n"
        "#ifdef __EMSCRIPTEN__\n"
        'extern "C" {\n'
        "bool runtime_editor_has_pending(void);\n"
        "uint32_t runtime_editor_claim_seq(void);\n"
        "const char *runtime_editor_claimed_data(void);\n"
        "uint32_t runtime_editor_claimed_length(void);\n"
        "void runtime_editor_finish_seq(uint32_t seq, const char *data, uint32_t len, bool ok);\n"
        "void runtime_editor_abort_claimed(uint32_t seq);\n"
        "}\n"
        "#else\n"
        "static bool runtime_editor_has_pending(void) { return false; }\n"
        "static uint32_t runtime_editor_claim_seq(void) { return 0; }\n"
        'static const char *runtime_editor_claimed_data(void) { return ""; }\n'
        "static uint32_t runtime_editor_claimed_length(void) { return 0; }\n"
        "static void runtime_editor_finish_seq(uint32_t, const char *, uint32_t, bool) {}\n"
        "static void runtime_editor_abort_claimed(uint32_t) {}\n"
        "#endif\n"
        "\n"
        + ruby_byte_array(script_bytes)
        + "\n"
        "bool mkxp_sandbox::mkxp_editor_has_pending() noexcept {\n"
        "    return runtime_editor_has_pending();\n"
        "}\n"
        "\n"
        "static VALUE run_editor_func(VALUE req_str) {\n"
        "    struct coro : boost::asio::coroutine {\n"
        "        typedef decl_slots<VALUE, ID, VALUE> slots;\n"
        "\n"
        "        VALUE operator()(VALUE req_str) {\n"
        "            BOOST_ASIO_CORO_REENTER (this) {\n"
        '                SANDBOX_AWAIT_S(1, rb_intern, "MkxpRuntimeEditor");\n'
        "                SANDBOX_AWAIT_S(0, rb_const_defined, sb()->rb_cObject(), SANDBOX_SLOT(1));\n"
        "                if (SANDBOX_SLOT(0) == 0) {\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                    sb().disable_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                    SANDBOX_AWAIT(rb_eval_string, (const char *)mkxp_game_editor_ruby_bytes);\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                    sb().reset_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                }\n"
        "                SANDBOX_AWAIT_S(0, rb_const_get, sb()->rb_cObject(), SANDBOX_SLOT(1));\n"
        '                SANDBOX_AWAIT_S(1, rb_intern, "dispatch");\n'
        "                SANDBOX_AWAIT_S(2, rb_ll2inum, (int64_t)rgssVer);\n"
        "                SANDBOX_AWAIT_S(0, rb_funcall, SANDBOX_SLOT(0), SANDBOX_SLOT(1), 2, req_str, SANDBOX_SLOT(2));\n"
        "            }\n"
        "            return SANDBOX_SLOT(0);\n"
        "        }\n"
        "    };\n"
        "    return sb()->bind<struct coro>()()(req_str);\n"
        "}\n"
        "\n"
        "static VALUE run_editor_rescue(VALUE arg, VALUE exception) {\n"
        "    struct coro : boost::asio::coroutine {\n"
        "        typedef decl_slots<VALUE, wasm_ptr_t> slots;\n"
        "\n"
        "        VALUE operator()(VALUE exception) {\n"
        "            BOOST_ASIO_CORO_REENTER (this) {\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                sb().reset_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "                SANDBOX_AWAIT_S(1, rb_obj_classname, exception);\n"
        '                LOG_PRINTF(RETRO_LOG_WARN, "[mkxp-z editor] rescued internal error (%s)\\n", (const char *)sb()->str(SANDBOX_SLOT(1)));\n'
        '                SANDBOX_AWAIT_S(0, rb_utf8_str_new_cstr, "{\\"type\\":\\"ERROR\\",\\"body\\":{\\"code\\":\\"RPG_GAME_EDITOR_UNAVAILABLE\\"}}");\n'
        "            }\n"
        "            return SANDBOX_SLOT(0);\n"
        "        }\n"
        "    };\n"
        "    return sb()->bind<struct coro>()()(exception);\n"
        "}\n"
        "\n"
        "void _sandbox_yield_run_editor::operator()() {\n"
        "    BOOST_ASIO_CORO_REENTER (this) {\n"
        "        claimed_seq = runtime_editor_claim_seq();\n"
        "        if (claimed_seq == 0) {\n"
        "            return;\n"
        "        }\n"
        "        sb().in_editor_call = true;\n"
        "        SANDBOX_AWAIT_S(0, rb_utf8_str_new, runtime_editor_claimed_data(), (wasm_ssize_t)runtime_editor_claimed_length());\n"
        "        SANDBOX_AWAIT_S(0, rb_rescue2, run_editor_func, SANDBOX_SLOT(0), run_editor_rescue, SANDBOX_NIL, sb()->rb_eException(), 0);\n"
        "        SANDBOX_AWAIT_S(1, rb_string_value_ptr, &SANDBOX_SLOT(0));\n"
        "        SANDBOX_AWAIT_S(2, get_bytesize, SANDBOX_SLOT(0));\n"
        "        sb().in_editor_call = false;\n"
        "        {\n"
        "            const uint32_t finished_seq = claimed_seq;\n"
        "            if (SANDBOX_SLOT(2) == 0) {\n"
        "                claimed_seq = 0;\n"
        '                runtime_editor_finish_seq(finished_seq, "", 0, false);\n'
        "            } else {\n"
        "                const struct sandbox_str_guard text = sb()->str(SANDBOX_SLOT(1), SANDBOX_SLOT(2));\n"
        "                claimed_seq = 0;\n"
        "                runtime_editor_finish_seq(finished_seq, (const char *)text, (uint32_t)SANDBOX_SLOT(2), true);\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
        "\n"
        "void _sandbox_yield_run_editor::end() noexcept {\n"
        "#ifdef MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "    sb().reset_syntax_transform_for_next_eval();\n"
        "#endif // MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES\n"
        "    sb().in_editor_call = false;\n"
        "    const uint32_t seq = claimed_seq;\n"
        "    claimed_seq = 0;\n"
        "    if (seq != 0) {\n"
        "        runtime_editor_abort_claimed(seq);\n"
        "    }\n"
        "}\n"
    )
    return replace_exact(source, anchor, anchor + addition)


def patch_core_cpp(source: str) -> str:
    header_anchor = '#include "core-options.h"\n'
    header_add = (
        '#include "core-options.h"\n'
        "#ifdef __EMSCRIPTEN__\n"
        'extern "C" {\n'
        "void runtime_game_failed(void);\n"
        "bool runtime_editor_is_running(void);\n"
        "uint32_t runtime_editor_pending_seq(void);\n"
        "uint32_t runtime_editor_claim_seq(void);\n"
        "void runtime_editor_finish_seq(uint32_t seq, const char *data, uint32_t len, bool ok);\n"
        "void runtime_editor_abort_pending_seq(uint32_t seq);\n"
        "void runtime_editor_abort_all(void);\n"
        "}\n"
        "#endif\n"
    )
    source = replace_exact(source, header_anchor, header_add)
    deinit_anchor = "static void deinit_sandbox() {\n"
    deinit_add = (
        "static void deinit_sandbox() {\n"
        "#ifdef __EMSCRIPTEN__\n"
        "    runtime_editor_abort_all();\n"
        "#endif\n"
    )
    source = replace_exact(source, deinit_anchor, deinit_add)
    unload_anchor = 'extern "C" RETRO_API void retro_unload_game() {\n    deinit_sandbox();\n}\n'
    poll_impl = (
        "#ifdef __EMSCRIPTEN__\n"
        'extern "C" void mkxp_runtime_poll_editor(void) {\n'
        "    const bool running = runtime_editor_is_running();\n"
        "    const uint32_t observed_pending_seq = running ? 0 : runtime_editor_pending_seq();\n"
        "    if (!running && observed_pending_seq == 0) {\n"
        "        return;\n"
        "    }\n"
        "    if (!mkxp_retro::sandbox.has_value() || !shared_state_initialized.load_relaxed() ||\n"
        "        frame_count == 0) {\n"
        "        if (running) {\n"
        "            runtime_editor_abort_all();\n"
        "        } else {\n"
        "            const uint32_t claimed = runtime_editor_claim_seq();\n"
        "            if (claimed != 0) {\n"
        '                static const char not_ready[] = "{\\"type\\":\\"ERROR\\",\\"body\\":{\\"code\\":\\"RPG_GAME_EDITOR_NOT_READY\\"}}";\n'
        "                runtime_editor_finish_seq(claimed, not_ready, (uint32_t)(sizeof(not_ready) - 1), true);\n"
        "            }\n"
        "        }\n"
        "        return;\n"
        "    }\n"
        "    if (!running && (!sb().at_editor_safepoint || sb().sandbox_yield_state == 2)) {\n"
        "        const uint32_t claimed = runtime_editor_claim_seq();\n"
        "        if (claimed != 0) {\n"
        '            static const char not_ready[] = "{\\"type\\":\\"ERROR\\",\\"body\\":{\\"code\\":\\"RPG_GAME_EDITOR_NOT_READY\\"}}";\n'
        "            runtime_editor_finish_seq(claimed, not_ready, (uint32_t)(sizeof(not_ready) - 1), true);\n"
        "        }\n"
        "        return;\n"
        "    }\n"
        "    boost::optional<bool> result = sb().run<struct main>();\n"
        "    if (result.has_value()) {\n"
        "        runtime_editor_abort_all();\n"
        "        if (!*result) {\n"
        '            LOG_PRINT(RETRO_LOG_ERROR, "Game threw an exception; terminating\\n");\n'
        "            runtime_game_failed();\n"
        "        }\n"
        "        deinit_sandbox();\n"
        "        return;\n"
        "    }\n"
        "    if (observed_pending_seq != 0) {\n"
        "        runtime_editor_abort_pending_seq(observed_pending_seq);\n"
        "    }\n"
        "}\n"
        "#endif\n\n"
    )
    return replace_exact(source, unload_anchor, poll_impl + unload_anchor)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    root = args.source / "mkxp-z"
    script_bytes = Path(__file__).with_name("game-editor.rb").read_bytes()
    targets = (
        ("binding-sandbox/sandbox.h", patch_sandbox_h),
        ("binding-sandbox/sandbox.cpp", patch_sandbox_cpp),
        ("binding-sandbox/binding-util.h", patch_binding_util_h),
        ("binding-sandbox/binding-util.cpp", lambda src: patch_binding_util_cpp(src, script_bytes)),
        ("src/core.cpp", patch_core_cpp),
    )
    for relative, patcher in targets:
        path = root / relative
        path.write_text(patcher(path.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

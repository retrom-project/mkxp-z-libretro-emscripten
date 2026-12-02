// Exercise the actual patched mkxp-z editor coroutine & poll cleanup against the real C mailbox.
#define __EMSCRIPTEN__ 1
#define MKXPZ_HAVE_SYNTAX_TRANSFORM_PATCHES 1

#include <atomic>
#include <boost/asio/coroutine.hpp>
#include <boost/optional.hpp>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <map>
#include <string>
#include <thread>
#include <type_traits>
#include <vector>

extern "C" {
#include "runtime-status.h"
int runtime_editor_submit(const char *request);
int runtime_editor_poll(void);
const char *runtime_editor_response_buffer(void);
uint32_t runtime_editor_response_length(void);
void runtime_editor_reset(void);
int runtime_get_game_result(void);
}

namespace mkxp_sandbox {
using VALUE = uint32_t;
using wasm_ptr_t = uint32_t;
using wasm_size_t = uint32_t;
using wasm_ssize_t = int32_t;

template <typename...> struct decl_slots {};

struct sandbox_str_guard {
    const char *ptr;
    explicit sandbox_str_guard(const char *p) : ptr(p) {}
    operator const char *() const { return ptr; }
};

static std::vector<std::string> g_ruby_strings;
static std::map<std::string, int> g_exec_counts;
static VALUE g_slot0 = 0;
static wasm_ptr_t g_slot1 = 0;
static wasm_size_t g_slot2 = 0;
static bool g_yield_before_rb_utf8_str_new = false;
static bool g_yield_before_rb_rescue2 = false;
static bool g_yield_before_rb_string_value_ptr = false;
static bool g_yield_before_get_bytesize = false;
static std::function<boost::optional<bool>()> g_run_hook;
static std::function<void()> g_active_coro_cleanup;
static int g_deinit_calls = 0;

struct bindings_mock {
    VALUE rb_eException() const { return 1; }
    sandbox_str_guard str(wasm_ptr_t ptr, wasm_size_t) const {
        assert(ptr > 0 && ptr <= g_ruby_strings.size());
        return sandbox_str_guard(g_ruby_strings[ptr - 1].c_str());
    }
};

struct main {};

struct sandbox {
    bool at_editor_safepoint = true;
    bool in_editor_call = false;
    uint8_t sandbox_yield_state = 0;
    int syntax_reset_calls = 0;
    bindings_mock b;

    bindings_mock *operator->() noexcept { return &b; }
    void reset_syntax_transform_for_next_eval() noexcept { ++syntax_reset_calls; }

    template <typename T> boost::optional<bool> run() {
        assert(g_run_hook);
        return g_run_hook();
    }
};

#include "actual-editor-struct.inc"
static_assert(std::is_trivially_destructible<_sandbox_yield_run_editor>::value,
              "_sandbox_yield_run_editor must remain trivially destructible for binding-base.h");
} // namespace mkxp_sandbox

namespace mkxp_retro {
static boost::optional<mkxp_sandbox::sandbox> sandbox;
}

namespace mkxp_sandbox {
static inline sandbox &sb() noexcept { return *mkxp_retro::sandbox; }
} // namespace mkxp_sandbox

using namespace mkxp_sandbox;

#define SANDBOX_NIL 0u
#define SANDBOX_SLOT(i) g_slot##i
#define RETRO_LOG_ERROR 0
#define LOG_PRINT(...) ((void)0)

static VALUE run_editor_func(VALUE v) { return v; }
static VALUE run_editor_rescue(VALUE, VALUE) { return 0; }

static VALUE mock_rb_utf8_str_new(const char *data, wasm_ssize_t len) {
    g_ruby_strings.emplace_back(data, (size_t)len);
    return (VALUE)g_ruby_strings.size();
}

static VALUE mock_rb_rescue2(VALUE (*)(VALUE), VALUE req_val, VALUE (*)(VALUE, VALUE), VALUE, VALUE, int) {
    assert(req_val > 0 && req_val <= g_ruby_strings.size());
    const std::string req = g_ruby_strings[req_val - 1];
    g_exec_counts[req] += 1;
    std::string reply = std::string("{\"reply\":") + req + "}";
    g_ruby_strings.push_back(reply);
    return (VALUE)g_ruby_strings.size();
}

static wasm_ptr_t mock_rb_string_value_ptr(VALUE *val) {
    return *val;
}

static wasm_size_t mock_get_bytesize(VALUE val) {
    assert(val > 0 && val <= g_ruby_strings.size());
    return (wasm_size_t)g_ruby_strings[val - 1].size();
}

#define SANDBOX_AWAIT_S(slot, fn, ...) \
    do { \
        if (g_yield_before_##fn) { \
            g_yield_before_##fn = false; \
            BOOST_ASIO_CORO_YIELD; \
        } \
        SANDBOX_SLOT(slot) = mock_##fn(__VA_ARGS__); \
    } while (0)

#include "actual-editor-coro.inc"

struct atomic_bool_mock {
    bool v = true;
    bool load_relaxed() const { return v; }
};
static atomic_bool_mock shared_state_initialized;
static uint64_t frame_count = 1;

static void deinit_sandbox() {
    ++g_deinit_calls;
#include "actual-deinit-editor.inc"
    if (g_active_coro_cleanup) {
        auto fn = std::move(g_active_coro_cleanup);
        g_active_coro_cleanup = nullptr;
        fn();
    }
    mkxp_retro::sandbox.reset();
}

#include "actual-poll-editor.inc"

static std::string read_reply() {
    return std::string(runtime_editor_response_buffer(), runtime_editor_response_length());
}

static void reset_env() {
    runtime_editor_reset();
    g_ruby_strings.clear();
    g_exec_counts.clear();
    g_slot0 = 0;
    g_slot1 = 0;
    g_slot2 = 0;
    g_yield_before_rb_utf8_str_new = false;
    g_yield_before_rb_rescue2 = false;
    g_yield_before_rb_string_value_ptr = false;
    g_yield_before_get_bytesize = false;
    g_run_hook = nullptr;
    g_active_coro_cleanup = nullptr;
    g_deinit_calls = 0;
    shared_state_initialized.v = true;
    frame_count = 1;
    mkxp_retro::sandbox.emplace();
    mkxp_retro::sandbox->at_editor_safepoint = true;
    mkxp_retro::sandbox->in_editor_call = false;
    mkxp_retro::sandbox->sandbox_yield_state = 0;
}

int main() {
    // 1. Coroutine normal completion: A finishes -> JS reads A and submits B -> A's end() runs.
    //    B must survive intact, then be claimed, executed once, and receive B's reply.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"A\"}") == 1);
    {
        _sandbox_yield_run_editor coro_a;
        coro_a();
        assert(coro_a.is_complete());
        assert(runtime_editor_poll() == 1);
        assert(read_reply() == "{\"reply\":{\"req\":\"A\"}}");
        runtime_editor_reset();

        assert(runtime_editor_submit("{\"req\":\"B\"}") == 1);
        assert(runtime_editor_has_pending());

        // Old bug: coro_a.end() called runtime_editor_abort_running(), killing B!
        coro_a.end();
        if (runtime_editor_poll() != 0 || !runtime_editor_has_pending()) {
            std::fprintf(stderr, "FAIL_CASE_1: coro_a.end() aborted new pending request B (poll=%d)\n",
                         runtime_editor_poll());
            return 1;
        }
    }
    {
        _sandbox_yield_run_editor coro_b;
        coro_b();
        assert(coro_b.is_complete());
        coro_b.end();
        assert(runtime_editor_poll() == 1);
        assert(read_reply() == "{\"reply\":{\"req\":\"B\"}}");
        assert(g_exec_counts["{\"req\":\"A\"}"] == 1);
        assert(g_exec_counts["{\"req\":\"B\"}"] == 1);
    }

    // 2. mkxp_runtime_poll_editor() tail cleanup: A completes inside sb().run() -> JS reads A and
    //    submits B before sb().run() returns -> poll tail runs. B must survive and execute once.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"A2\"}") == 1);
    g_run_hook = [&]() -> boost::optional<bool> {
        _sandbox_yield_run_editor coro_a;
        coro_a();
        coro_a.end();
        assert(runtime_editor_poll() == 1);
        assert(read_reply() == "{\"reply\":{\"req\":\"A2\"}}");
        runtime_editor_reset();
        assert(runtime_editor_submit("{\"req\":\"B2\"}") == 1);
        return boost::none;
    };
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != 0 || !runtime_editor_has_pending()) {
        std::fprintf(stderr, "FAIL_CASE_2: mkxp_runtime_poll_editor() tail aborted new pending request B2 (poll=%d)\n",
                     runtime_editor_poll());
        return 2;
    }
    g_run_hook = [&]() -> boost::optional<bool> {
        _sandbox_yield_run_editor coro_b;
        coro_b();
        coro_b.end();
        return boost::none;
    };
    mkxp_runtime_poll_editor();
    assert(runtime_editor_poll() == 1);
    assert(read_reply() == "{\"reply\":{\"req\":\"B2\"}}");
    assert(g_exec_counts["{\"req\":\"A2\"}"] == 1);
    assert(g_exec_counts["{\"req\":\"B2\"}"] == 1);

    // 3. mkxp_runtime_poll_editor() tail cleanup when the SAME observed request A3 was NOT claimed.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"A3\"}") == 1);
    g_run_hook = [&]() -> boost::optional<bool> {
        // Fails to claim A3
        return boost::none;
    };
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != -1 || read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_3: unclaimed observed request A3 was not aborted by poll tail\n");
        return 3;
    }

    // 4. Coroutine abnormal exit AFTER claiming A4: end() must abort A4, reset in_editor_call,
    //    and a subsequent B4 submitted afterward must not be affected.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"A4\"}") == 1);
    g_yield_before_rb_rescue2 = true;
    {
        _sandbox_yield_run_editor coro_a4;
        coro_a4();
        assert(!coro_a4.is_complete());
        assert(runtime_editor_is_running());
        assert(sb().in_editor_call);

        // Abnormal unwind destroys coroutine before completion
        coro_a4.end();
        if (runtime_editor_poll() != -1 || runtime_editor_is_running() || sb().in_editor_call ||
            read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
            std::fprintf(stderr, "FAIL_CASE_4: abnormal coro exit did not cleanly abort A4\n");
            return 4;
        }
        runtime_editor_reset();
        assert(runtime_editor_submit("{\"req\":\"B4\"}") == 1);
        // Repeating end() on already-cleaned coroutine must not abort B4
        coro_a4.end();
        assert(runtime_editor_poll() == 0 && runtime_editor_has_pending());
    }
    {
        _sandbox_yield_run_editor coro_b4;
        coro_b4();
        coro_b4.end();
        assert(runtime_editor_poll() == 1);
        assert(read_reply() == "{\"reply\":{\"req\":\"B4\"}}");
        assert(g_exec_counts["{\"req\":\"B4\"}"] == 1);
    }

    // 5. Coroutine fails to claim -> B5 arrives -> coroutine destructs (end()): B5 must survive.
    reset_env();
    {
        _sandbox_yield_run_editor coro_miss;
        coro_miss(); // Mailbox idle -> claim fails and returns
        assert(runtime_editor_submit("{\"req\":\"B5\"}") == 1);
        coro_miss.end();
        if (runtime_editor_poll() != 0 || !runtime_editor_has_pending()) {
            std::fprintf(stderr, "FAIL_CASE_5: failed-claim coro end() aborted newly arrived B5\n");
            return 5;
        }
    }
    {
        _sandbox_yield_run_editor coro_b5;
        coro_b5();
        coro_b5.end();
        assert(runtime_editor_poll() == 1);
        assert(read_reply() == "{\"reply\":{\"req\":\"B5\"}}");
        assert(g_exec_counts["{\"req\":\"B5\"}"] == 1);
    }

    // 6a. Sandbox unload (deinit_sandbox) with a PENDING request wakes waiter.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"UNLOAD_PENDING\"}") == 1);
    deinit_sandbox();
    if (runtime_editor_poll() != -1 || read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_6A: deinit_sandbox did not wake pending request\n");
        return 6;
    }

    // 6b. Sandbox unload (deinit_sandbox) with a RUNNING request wakes waiter cleanly.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"UNLOAD_RUNNING\"}") == 1);
    g_yield_before_rb_rescue2 = true;
    {
        _sandbox_yield_run_editor coro_run;
        coro_run();
        assert(runtime_editor_is_running());
        g_active_coro_cleanup = [&]() { coro_run.end(); };
        deinit_sandbox();
        if (runtime_editor_poll() != -1 || runtime_editor_is_running() ||
            read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
            std::fprintf(stderr, "FAIL_CASE_6B: deinit_sandbox did not wake running request\n");
            return 7;
        }
    }

    // 6c. Game exits/throws during mkxp_runtime_poll_editor() with an unfinished request.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"CRASH\"}") == 1);
    g_run_hook = [&]() -> boost::optional<bool> {
        return boost::optional<bool>(false);
    };
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != -1 || runtime_get_game_result() != -1 || g_deinit_calls != 1 ||
        read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_6C: poll termination did not abort unfinished request and deinit\n");
        return 8;
    }

    // 7. Mid-execution yield inside mkxp_runtime_poll_editor(): A yields while EDITOR_RUNNING;
    //    poll tail must NOT abort running A; next poll resumes A, JS submits B before poll returns,
    //    and B survives and executes once.
    reset_env();
    assert(runtime_editor_submit("{\"req\":\"A7\"}") == 1);
    g_yield_before_rb_rescue2 = true;
    {
        _sandbox_yield_run_editor coro_a7;
        g_run_hook = [&]() -> boost::optional<bool> {
            coro_a7();
            if (coro_a7.is_complete()) {
                coro_a7.end();
                assert(runtime_editor_poll() == 1);
                assert(read_reply() == "{\"reply\":{\"req\":\"A7\"}}");
                runtime_editor_reset();
                assert(runtime_editor_submit("{\"req\":\"B7\"}") == 1);
            }
            return boost::none;
        };
        mkxp_runtime_poll_editor();
        if (!runtime_editor_is_running() || runtime_editor_poll() != 0 || coro_a7.is_complete()) {
            std::fprintf(stderr, "FAIL_CASE_7A: poll tail aborted mid-yield running request A7\n");
            return 9;
        }
        mkxp_runtime_poll_editor();
        if (!coro_a7.is_complete() || runtime_editor_poll() != 0 || !runtime_editor_has_pending()) {
            std::fprintf(stderr, "FAIL_CASE_7B: resumed A7 or newly arrived B7 corrupted\n");
            return 10;
        }
    }
    g_run_hook = [&]() -> boost::optional<bool> {
        _sandbox_yield_run_editor coro_b7;
        coro_b7();
        coro_b7.end();
        return boost::none;
    };
    mkxp_runtime_poll_editor();
    assert(runtime_editor_poll() == 1);
    assert(read_reply() == "{\"reply\":{\"req\":\"B7\"}}");
    assert(g_exec_counts["{\"req\":\"A7\"}"] == 1);
    assert(g_exec_counts["{\"req\":\"B7\"}"] == 1);

    // 8. Unready sandbox (frame_count == 0 or !at_editor_safepoint) returns NOT_READY cleanly;
    //    running request with missing sandbox aborts cleanly.
    reset_env();
    frame_count = 0;
    assert(runtime_editor_submit("{\"req\":\"EARLY\"}") == 1);
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != 1 || read_reply().find("RPG_GAME_EDITOR_NOT_READY") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_8A: frame_count==0 did not return NOT_READY\n");
        return 11;
    }
    runtime_editor_reset();
    frame_count = 1;
    sb().at_editor_safepoint = false;
    assert(runtime_editor_submit("{\"req\":\"NOSAFE\"}") == 1);
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != 1 || read_reply().find("RPG_GAME_EDITOR_NOT_READY") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_8B: !at_editor_safepoint did not return NOT_READY\n");
        return 12;
    }
    runtime_editor_reset();
    assert(runtime_editor_submit("{\"req\":\"ORPHAN\"}") == 1);
    assert(runtime_editor_claim_seq() != 0);
    mkxp_retro::sandbox.reset();
    mkxp_runtime_poll_editor();
    if (runtime_editor_poll() != -1 || runtime_editor_is_running() ||
        read_reply().find("RPG_GAME_EDITOR_UNAVAILABLE") == std::string::npos) {
        std::fprintf(stderr, "FAIL_CASE_8C: running request with absent sandbox was not aborted\n");
        return 13;
    }

    // 9. Real two-thread concurrent stress test across 2,000 back-to-back requests with deliberate
    //    thread yields between coroutine finish, coro.end(), and poll tail cleanup.
    reset_env();
    constexpr int kStressRequests = 2000;
    std::atomic<bool> producer_done{false};
    std::atomic<int> stress_error{0};
    g_run_hook = [&]() -> boost::optional<bool> {
        _sandbox_yield_run_editor coro;
        coro();
        if (coro.is_complete()) {
            std::this_thread::yield();
            coro.end();
            std::this_thread::yield();
        }
        return boost::none;
    };
    std::thread core_worker([&]() {
        while (!producer_done.load(std::memory_order_acquire) ||
               runtime_editor_has_pending() || runtime_editor_is_running()) {
            if (runtime_editor_has_pending() || runtime_editor_is_running()) {
                mkxp_runtime_poll_editor();
            } else {
                std::this_thread::yield();
            }
        }
    });
    for (int i = 0; i < kStressRequests; ++i) {
        const std::string req = std::string("{\"id\":") + std::to_string(i) + "}";
        const std::string expected = std::string("{\"reply\":") + req + "}";
        while (runtime_editor_submit(req.c_str()) != 1) {
            std::this_thread::yield();
        }
        int poll = 0;
        while ((poll = runtime_editor_poll()) == 0) {
            std::this_thread::yield();
        }
        const std::string got = read_reply();
        if (poll != 1 || got != expected) {
            std::fprintf(stderr, "FAIL_CASE_9: iter=%d poll=%d expected=%s got=%s\n",
                         i, poll, expected.c_str(), got.c_str());
            stress_error.store(14, std::memory_order_release);
            break;
        }
        // Alternate explicit reset vs direct re-submit from EDITOR_DONE
        if ((i & 1) == 0) {
            runtime_editor_reset();
        }
    }
    producer_done.store(true, std::memory_order_release);
    core_worker.join();
    if (stress_error.load(std::memory_order_acquire) != 0) {
        return stress_error.load(std::memory_order_acquire);
    }

    std::puts("MAILBOX_INTERLEAVING_OK");
    return 0;
}

/* Read-only browser status, shared with RetroArch's core thread. */
#include "runtime-status.h"
#include <stdint.h>
#include <string.h>

#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#else
#define EMSCRIPTEN_KEEPALIVE
#endif

static uint32_t presented_frames;
enum { STATE_RUNNING = 3, STATE_SUCCEEDED = 4, STATE_FAILED = -1 };
static int state_operation;
static int exit_requested;
static int game_result;

enum {
   EDITOR_IDLE = 0,
   EDITOR_WRITING = 1,
   EDITOR_PENDING = 2,
   EDITOR_RUNNING = 3,
   EDITOR_DONE = 4,
   EDITOR_ERROR = -1
};
static int editor_state;
static uint32_t editor_req_seq;
static char editor_req_buf[RUNTIME_EDITOR_MAX_REQUEST_BYTES + 1];
static uint32_t editor_req_len;
static char editor_res_buf[RUNTIME_EDITOR_MAX_RESPONSE_BYTES + 1];
static uint32_t editor_res_len;

/* A Ruby exception can stop game rendering while RetroArch stays alive. */
void runtime_game_failed(void)
{
   __atomic_store_n(&game_result, -1, __ATOMIC_RELEASE);
}

EMSCRIPTEN_KEEPALIVE int runtime_get_game_result(void)
{
   return __atomic_load_n(&game_result, __ATOMIC_ACQUIRE);
}

/* The browser must not execute C++ destructors while the core/audio threads
 * still use their globals. Only publish intent here; the core loop owns exit. */
EMSCRIPTEN_KEEPALIVE void runtime_request_exit(void)
{
   __atomic_store_n(&exit_requested, 1, __ATOMIC_RELEASE);
}

bool runtime_take_exit_request(void)
{
   return __atomic_exchange_n(&exit_requested, 0, __ATOMIC_ACQ_REL) != 0;
}

EMSCRIPTEN_KEEPALIVE uint32_t runtime_get_frame_count(void)
{
   return __atomic_load_n(&presented_frames, __ATOMIC_ACQUIRE);
}

EMSCRIPTEN_KEEPALIVE int runtime_get_state_result(void)
{
   int state = __atomic_load_n(&state_operation, __ATOMIC_ACQUIRE);
   return state == STATE_SUCCEEDED ? 1 : state == STATE_FAILED ? -1 : 0;
}

void runtime_frame_presented(void)
{
   __atomic_fetch_add(&presented_frames, 1, __ATOMIC_RELEASE);
}

EMSCRIPTEN_KEEPALIVE int runtime_request_state(int operation)
{
   int previous;
   if (operation != RUNTIME_STATE_SAVE && operation != RUNTIME_STATE_RESTORE)
      return 0;
   previous = __atomic_load_n(&state_operation, __ATOMIC_ACQUIRE);
   do {
      if (previous != 0 && previous != STATE_SUCCEEDED && previous != STATE_FAILED)
         return 0;
   } while (!__atomic_compare_exchange_n(&state_operation, &previous, operation,
               false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE));
   return 1;
}

int runtime_take_state_request(void)
{
   int requested = __atomic_load_n(&state_operation, __ATOMIC_ACQUIRE);
   if (requested != RUNTIME_STATE_SAVE && requested != RUNTIME_STATE_RESTORE)
      return 0;
   return __atomic_compare_exchange_n(&state_operation, &requested, STATE_RUNNING,
         false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE) ? requested : 0;
}

void runtime_state_finished(bool success)
{
   __atomic_store_n(&state_operation, success ? STATE_SUCCEEDED : STATE_FAILED, __ATOMIC_RELEASE);
}

static uint32_t bounded_strlen(const char *text, uint32_t limit)
{
   uint32_t length = 0;
   if (!text)
      return 0;
   while (length <= limit && text[length] != '\0')
      length++;
   return length;
}

EMSCRIPTEN_KEEPALIVE int runtime_editor_submit(const char *request)
{
   uint32_t len = bounded_strlen(request, RUNTIME_EDITOR_MAX_REQUEST_BYTES);
   int previous;
   uint32_t seq;
   if (len == 0 || len > RUNTIME_EDITOR_MAX_REQUEST_BYTES)
      return 0;
   previous = __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE);
   do {
      if (previous != EDITOR_IDLE && previous != EDITOR_DONE && previous != EDITOR_ERROR)
         return 0;
   } while (!__atomic_compare_exchange_n(&editor_state, &previous, EDITOR_WRITING,
               false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE));
   memcpy(editor_req_buf, request, len);
   editor_req_buf[len] = '\0';
   editor_req_len = len;
   seq = __atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED) + 1;
   if (seq == 0)
      seq = 1;
   __atomic_store_n(&editor_req_seq, seq, __ATOMIC_RELAXED);
   __atomic_store_n(&editor_state, EDITOR_PENDING, __ATOMIC_RELEASE);
   return 1;
}

EMSCRIPTEN_KEEPALIVE int runtime_editor_poll(void)
{
   int state = __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE);
   return state == EDITOR_DONE ? 1 : state == EDITOR_ERROR ? -1 : 0;
}

EMSCRIPTEN_KEEPALIVE const char *runtime_editor_response_buffer(void)
{
   return editor_res_buf;
}

EMSCRIPTEN_KEEPALIVE uint32_t runtime_editor_response_length(void)
{
   return __atomic_load_n(&editor_res_len, __ATOMIC_ACQUIRE);
}

EMSCRIPTEN_KEEPALIVE void runtime_editor_reset(void)
{
   int previous = __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE);
   while (previous == EDITOR_DONE || previous == EDITOR_ERROR) {
      if (__atomic_compare_exchange_n(&editor_state, &previous, EDITOR_IDLE,
            false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
         return;
   }
}

bool runtime_editor_has_pending(void)
{
   return __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) == EDITOR_PENDING;
}

bool runtime_editor_is_running(void)
{
   return __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) == EDITOR_RUNNING;
}

uint32_t runtime_editor_pending_seq(void)
{
   if (__atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) != EDITOR_PENDING)
      return 0;
   return __atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED);
}

uint32_t runtime_editor_claim_seq(void)
{
   int expected = EDITOR_PENDING;
   if (!__atomic_compare_exchange_n(&editor_state, &expected, EDITOR_RUNNING,
         false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
      return 0;
   return __atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED);
}

const char *runtime_editor_claimed_data(void)
{
   return editor_req_buf;
}

uint32_t runtime_editor_claimed_length(void)
{
   return editor_req_len;
}

static void editor_store_response(const char *data, uint32_t len, bool ok)
{
   static const char unavailable[] = "{\"type\":\"ERROR\",\"body\":{\"code\":\"RPG_GAME_EDITOR_UNAVAILABLE\"}}";
   static const char too_large[] = "{\"type\":\"ERROR\",\"body\":{\"code\":\"RPG_GAME_EDITOR_TOO_LARGE\"}}";
   if (!data || len == 0) {
      data = unavailable;
      len = (uint32_t)(sizeof(unavailable) - 1);
      ok = false;
   } else if (len > RUNTIME_EDITOR_MAX_RESPONSE_BYTES) {
      data = too_large;
      len = (uint32_t)(sizeof(too_large) - 1);
      ok = false;
   }
   memcpy(editor_res_buf, data, len);
   editor_res_buf[len] = '\0';
   __atomic_store_n(&editor_res_len, len, __ATOMIC_RELEASE);
   __atomic_store_n(&editor_state, ok ? EDITOR_DONE : EDITOR_ERROR, __ATOMIC_RELEASE);
}

void runtime_editor_finish_seq(uint32_t seq, const char *data, uint32_t len, bool ok)
{
   if (seq == 0)
      return;
   if (__atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) != EDITOR_RUNNING)
      return;
   if (__atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED) != seq)
      return;
   editor_store_response(data, len, ok);
}

void runtime_editor_abort_claimed(uint32_t seq)
{
   if (seq == 0)
      return;
   if (__atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) != EDITOR_RUNNING)
      return;
   if (__atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED) != seq)
      return;
   editor_store_response(NULL, 0, false);
}

void runtime_editor_abort_pending_seq(uint32_t seq)
{
   int expected = EDITOR_PENDING;
   if (seq == 0)
      return;
   if (__atomic_load_n(&editor_state, __ATOMIC_ACQUIRE) != EDITOR_PENDING)
      return;
   if (__atomic_load_n(&editor_req_seq, __ATOMIC_RELAXED) != seq)
      return;
   if (__atomic_compare_exchange_n(&editor_state, &expected, EDITOR_RUNNING,
         false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
      editor_store_response(NULL, 0, false);
}

void runtime_editor_abort_all(void)
{
   int state = __atomic_load_n(&editor_state, __ATOMIC_ACQUIRE);
   if (state == EDITOR_PENDING) {
      int expected = EDITOR_PENDING;
      if (__atomic_compare_exchange_n(&editor_state, &expected, EDITOR_RUNNING,
            false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
         editor_store_response(NULL, 0, false);
   } else if (state == EDITOR_RUNNING) {
      editor_store_response(NULL, 0, false);
   }
}

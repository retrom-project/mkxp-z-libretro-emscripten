/* Thread-safe browser lifecycle observations; no game or host-specific state. */
#ifndef MKXP_WEB_RUNTIME_STATUS_H
#define MKXP_WEB_RUNTIME_STATUS_H

#include <stdbool.h>
#include <stdint.h>

void runtime_frame_presented(void);
void runtime_game_failed(void);
enum { RUNTIME_STATE_SAVE = 1, RUNTIME_STATE_RESTORE = 2 };
int runtime_take_state_request(void);
void runtime_state_finished(bool success);
bool runtime_take_exit_request(void);

enum {
   RUNTIME_EDITOR_MAX_REQUEST_BYTES = 16384,
   RUNTIME_EDITOR_MAX_RESPONSE_BYTES = 262144
};
bool runtime_editor_has_pending(void);
bool runtime_editor_is_running(void);
uint32_t runtime_editor_pending_seq(void);
uint32_t runtime_editor_claim_seq(void);
const char *runtime_editor_claimed_data(void);
uint32_t runtime_editor_claimed_length(void);
void runtime_editor_finish_seq(uint32_t seq, const char *data, uint32_t len, bool ok);
void runtime_editor_abort_claimed(uint32_t seq);
void runtime_editor_abort_pending_seq(uint32_t seq);
void runtime_editor_abort_all(void);
void mkxp_runtime_poll_editor(void);

#endif

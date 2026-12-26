#ifndef MKXPZ_RETROM_TEXT_HOOK_H
#define MKXPZ_RETROM_TEXT_HOOK_H

#include <cstddef>
#include <cstdint>
#include <string>

#ifdef __cplusplus
extern "C" {
#endif

bool retrom_text_hook_font_priority(void) noexcept;

#ifdef __cplusplus
}

namespace retrom_text_hook {

void init_from_env() noexcept;
void reset() noexcept;
bool load_from_file(const char *path) noexcept;
bool load_from_bytes(const uint8_t *data, size_t size) noexcept;

bool is_active() noexcept;
bool font_priority() noexcept;

bool translate_text(const std::string &input, std::string &output) noexcept;
bool translate_speaker(const std::string &input, std::string &output) noexcept;
bool translate_id(
    const std::string &file,
    const std::string &id,
    const std::string &fallback,
    std::string &output
) noexcept;

} // namespace retrom_text_hook
#endif

#endif // MKXPZ_RETROM_TEXT_HOOK_H

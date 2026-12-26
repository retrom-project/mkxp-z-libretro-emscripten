#include "retrom-text-hook.h"

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

static const char kMagic[8] = {'R', 'T', 'X', 'T', 'T', 'H', 'K', '1'};
static const uint32_t kVersion = 1u;
static const uint32_t kFlagFontPriority = 1u << 0;
static const size_t kMinPayloadBytes = 28u;
static const size_t kMaxPayloadBytes = 64u * 1024u * 1024u;
static const uint32_t kMaxSectionEntries = 2000000u;
static const uint32_t kMaxStringBytes = 1048576u;
static const int kMaxRecursionDepth = 8;

static const char kBracketOpen[] = "\xE3\x80\x90";  // 【
static const char kBracketClose[] = "\xE3\x80\x91"; // 】
static const char kFullwidthSpace[] = "\xE3\x80\x80"; // 　

struct HookState {
    bool active = false;
    bool font_priority = false;
    std::unordered_map<std::string, std::string> speakers;
    std::unordered_map<std::string, std::string> by_id_scoped;
    std::unordered_map<std::string, std::string> by_id_basename;
    std::unordered_set<std::string> by_id_basename_ambiguous;
    std::unordered_map<std::string, std::string> by_text;
    std::unordered_set<std::string> translated_values;
};

HookState g_state;
std::atomic<bool> g_active(false);
std::atomic<bool> g_font_priority(false);

inline uint32_t read_u32_le(const uint8_t *p) noexcept {
    return (uint32_t)p[0]
        | ((uint32_t)p[1] << 8)
        | ((uint32_t)p[2] << 16)
        | ((uint32_t)p[3] << 24);
}

bool is_valid_utf8(const uint8_t *data, size_t len) noexcept {
    size_t i = 0;
    while (i < len) {
        const uint8_t b0 = data[i];
        if (b0 <= 0x7Fu) {
            i += 1;
        } else if (b0 >= 0xC2u && b0 <= 0xDFu) {
            if (i + 1 >= len) return false;
            const uint8_t b1 = data[i + 1];
            if ((b1 & 0xC0u) != 0x80u) return false;
            i += 2;
        } else if (b0 == 0xE0u) {
            if (i + 2 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            if (b1 < 0xA0u || b1 > 0xBFu || (b2 & 0xC0u) != 0x80u) return false;
            i += 3;
        } else if ((b0 >= 0xE1u && b0 <= 0xECu) || (b0 >= 0xEEu && b0 <= 0xEFu)) {
            if (i + 2 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            if ((b1 & 0xC0u) != 0x80u || (b2 & 0xC0u) != 0x80u) return false;
            i += 3;
        } else if (b0 == 0xEDu) {
            if (i + 2 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            if (b1 < 0x80u || b1 > 0x9Fu || (b2 & 0xC0u) != 0x80u) return false;
            i += 3;
        } else if (b0 == 0xF0u) {
            if (i + 3 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            const uint8_t b3 = data[i + 3];
            if (b1 < 0x90u || b1 > 0xBFu || (b2 & 0xC0u) != 0x80u || (b3 & 0xC0u) != 0x80u) return false;
            i += 4;
        } else if (b0 >= 0xF1u && b0 <= 0xF3u) {
            if (i + 3 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            const uint8_t b3 = data[i + 3];
            if ((b1 & 0xC0u) != 0x80u || (b2 & 0xC0u) != 0x80u || (b3 & 0xC0u) != 0x80u) return false;
            i += 4;
        } else if (b0 == 0xF4u) {
            if (i + 3 >= len) return false;
            const uint8_t b1 = data[i + 1];
            const uint8_t b2 = data[i + 2];
            const uint8_t b3 = data[i + 3];
            if (b1 < 0x80u || b1 > 0x8Fu || (b2 & 0xC0u) != 0x80u || (b3 & 0xC0u) != 0x80u) return false;
            i += 4;
        } else {
            return false;
        }
    }
    return true;
}

inline char ascii_tolower_char(char c) noexcept {
    return (c >= 'A' && c <= 'Z') ? (char)(c + ('a' - 'A')) : c;
}

std::string ascii_lower(const std::string &s) {
    std::string out = s;
    for (size_t i = 0; i < out.size(); ++i) {
        out[i] = ascii_tolower_char(out[i]);
    }
    return out;
}

inline bool is_ascii_space(unsigned char c) noexcept {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\v' || c == '\f';
}

inline bool is_ascii_alpha(unsigned char c) noexcept {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

inline bool is_ascii_alnum(unsigned char c) noexcept {
    return is_ascii_alpha(c) || (c >= '0' && c <= '9');
}

std::string trim_ascii(const std::string &s) {
    size_t start = 0;
    size_t end = s.size();
    while (start < end && is_ascii_space((unsigned char)s[start])) {
        ++start;
    }
    while (end > start && is_ascii_space((unsigned char)s[end - 1])) {
        --end;
    }
    return s.substr(start, end - start);
}

std::string normalize_crlf(const std::string &s) {
    if (s.find("\r\n") == std::string::npos) {
        return s;
    }
    std::string out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '\r' && i + 1 < s.size() && s[i + 1] == '\n') {
            continue;
        }
        out.push_back(s[i]);
    }
    return out;
}

std::string normalize_file_path(const std::string &raw) {
    std::string s = trim_ascii(raw);
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '\\') {
            s[i] = '/';
        }
    }
    while (!s.empty()) {
        if (s.size() >= 2 && s[0] == '.' && s[1] == '/') {
            s.erase(0, 2);
        } else if (s[0] == '/') {
            s.erase(0, 1);
        } else {
            break;
        }
    }
    return s;
}

bool is_disallowed_file_path(const std::string &norm_path) noexcept {
    if (norm_path.empty()) {
        return true;
    }
    if (norm_path.size() >= 5) {
        const size_t off = norm_path.size() - 5;
        if (norm_path[off] == '.'
            && ascii_tolower_char(norm_path[off + 1]) == 'j'
            && ascii_tolower_char(norm_path[off + 2]) == 's'
            && ascii_tolower_char(norm_path[off + 3]) == 'o'
            && ascii_tolower_char(norm_path[off + 4]) == 'n') {
            return true;
        }
    }
    return false;
}

std::string extract_basename_lower(const std::string &norm_lower) {
    const size_t slash = norm_lower.rfind('/');
    return (slash == std::string::npos) ? norm_lower : norm_lower.substr(slash + 1);
}

bool read_section(
    const uint8_t *data,
    size_t size,
    size_t &pos,
    std::vector<std::pair<std::string, std::string>> &out_pairs
) {
    if (pos + 4 > size) {
        return false;
    }
    const uint32_t count = read_u32_le(data + pos);
    pos += 4;
    if (count > kMaxSectionEntries) {
        return false;
    }
    if ((size - pos) / 8u < (size_t)count) {
        return false;
    }
    out_pairs.clear();
    out_pairs.reserve(count);
    for (uint32_t i = 0; i < count; ++i) {
        if (pos + 4 > size) {
            return false;
        }
        const uint32_t key_len = read_u32_le(data + pos);
        pos += 4;
        if (key_len > kMaxStringBytes || key_len > size - pos || size - pos - key_len < 4) {
            return false;
        }
        const uint8_t *key_ptr = data + pos;
        if (!is_valid_utf8(key_ptr, key_len)) {
            return false;
        }
        pos += key_len;

        const uint32_t val_len = read_u32_le(data + pos);
        pos += 4;
        if (val_len > kMaxStringBytes || val_len > size - pos) {
            return false;
        }
        const uint8_t *val_ptr = data + pos;
        if (!is_valid_utf8(val_ptr, val_len)) {
            return false;
        }
        pos += val_len;

        out_pairs.emplace_back(
            std::string((const char *)key_ptr, key_len),
            std::string((const char *)val_ptr, val_len)
        );
    }
    return true;
}

inline bool is_fullwidth_space_at(const std::string &s, size_t pos) noexcept {
    return pos + 3 <= s.size()
        && (unsigned char)s[pos] == 0xE3u
        && (unsigned char)s[pos + 1] == 0x80u
        && (unsigned char)s[pos + 2] == 0x80u;
}

void split_edge_whitespace(
    const std::string &s,
    size_t &core_start,
    size_t &core_end
) noexcept {
    size_t start = 0;
    size_t end = s.size();
    while (start < end) {
        if (is_ascii_space((unsigned char)s[start])) {
            start += 1;
        } else if (is_fullwidth_space_at(s, start)) {
            start += 3;
        } else {
            break;
        }
    }
    while (end > start) {
        if (is_ascii_space((unsigned char)s[end - 1])) {
            end -= 1;
        } else if (end >= start + 3 && is_fullwidth_space_at(s, end - 3)) {
            end -= 3;
        } else {
            break;
        }
    }
    core_start = start;
    core_end = end;
}

bool is_already_translated(const HookState &state, const std::string &text) {
    if (state.translated_values.find(text) != state.translated_values.end()) {
        return true;
    }
    if (text.find("\r\n") != std::string::npos) {
        const std::string norm = normalize_crlf(text);
        if (state.translated_values.find(norm) != state.translated_values.end()) {
            return true;
        }
    }
    return false;
}

bool lookup_direct(const HookState &state, const std::string &text, std::string &out) {
    auto it = state.by_text.find(text);
    if (it != state.by_text.end()) {
        out = it->second;
        return out != text;
    }
    if (text.find("\r\n") != std::string::npos) {
        const std::string norm = normalize_crlf(text);
        it = state.by_text.find(norm);
        if (it != state.by_text.end()) {
            out = it->second;
            return out != text;
        }
        auto sp_it = state.speakers.find(norm);
        if (sp_it != state.speakers.end()) {
            out = sp_it->second;
            return out != text;
        }
    }
    auto sp_it = state.speakers.find(text);
    if (sp_it != state.speakers.end()) {
        out = sp_it->second;
        return out != text;
    }
    return false;
}

bool lookup_speaker_direct(const HookState &state, const std::string &text, std::string &out) {
    auto sp_it = state.speakers.find(text);
    if (sp_it != state.speakers.end()) {
        out = sp_it->second;
        return out != text;
    }
    auto tx_it = state.by_text.find(text);
    if (tx_it != state.by_text.end()) {
        out = tx_it->second;
        return out != text;
    }
    return false;
}

bool translate_speaker_impl(const HookState &state, const std::string &input, std::string &output) {
    if (!state.active || input.empty()) {
        return false;
    }
    if (is_already_translated(state, input)) {
        return false;
    }
    if (lookup_speaker_direct(state, input, output)) {
        return true;
    }

    size_t core_start = 0;
    size_t core_end = 0;
    split_edge_whitespace(input, core_start, core_end);
    if (core_start >= core_end) {
        return false;
    }
    const std::string leading = input.substr(0, core_start);
    const std::string core = input.substr(core_start, core_end - core_start);
    const std::string trailing = input.substr(core_end);

    if (core.size() != input.size()) {
        if (is_already_translated(state, core)) {
            return false;
        }
        std::string mapped;
        if (lookup_speaker_direct(state, core, mapped)) {
            output = leading + mapped + trailing;
            return output != input;
        }
    }

    if (core.size() > 6
        && core.compare(0, 3, kBracketOpen) == 0
        && core.compare(core.size() - 3, 3, kBracketClose) == 0) {
        const std::string inner = core.substr(3, core.size() - 6);
        if (inner.find(kBracketOpen) == std::string::npos
            && inner.find(kBracketClose) == std::string::npos
            && !is_already_translated(state, inner)) {
            std::string mapped;
            if (lookup_speaker_direct(state, inner, mapped)) {
                output = leading + kBracketOpen + mapped + kBracketClose + trailing;
                return output != input;
            }
        }
    }
    return false;
}

// Match an optional box prefix (□, ■, 〼) at pos; returns byte length (0 or 3).
size_t match_box_prefix(const std::string &s, size_t pos) noexcept {
    if (pos + 3 > s.size()) {
        return 0;
    }
    const unsigned char b0 = (unsigned char)s[pos];
    const unsigned char b1 = (unsigned char)s[pos + 1];
    const unsigned char b2 = (unsigned char)s[pos + 2];
    // □ = E2 96 A1, ■ = E2 96 A0, 〼 = E3 80 BC
    if ((b0 == 0xE2u && b1 == 0x96u && (b2 == 0xA0u || b2 == 0xA1u))
        || (b0 == 0xE3u && b1 == 0x80u && b2 == 0xBCu)) {
        return 3;
    }
    return 0;
}

// Match leading closing brackets/quotes + whitespace: 】, 」, 』, ）, ASCII space, 　.
size_t match_leading_close_brackets(const std::string &s) noexcept {
    size_t pos = 0;
    while (pos < s.size()) {
        if (is_ascii_space((unsigned char)s[pos])) {
            pos += 1;
            continue;
        }
        if (pos + 3 <= s.size()) {
            const unsigned char b0 = (unsigned char)s[pos];
            const unsigned char b1 = (unsigned char)s[pos + 1];
            const unsigned char b2 = (unsigned char)s[pos + 2];
            const bool is_close =
                (b0 == 0xE3u && b1 == 0x80u && (b2 == 0x80u || b2 == 0x8Du || b2 == 0x8Fu || b2 == 0x91u)) // 　 」 』 】
                || (b0 == 0xEFu && b1 == 0xBCu && b2 == 0x89u); // ）
            if (is_close) {
                pos += 3;
                continue;
            }
        }
        break;
    }
    return pos;
}

// Match one RGSS escape code starting at s[pos] (where s[pos] is '\\' or 0x1B).
// Returns byte length of the escape token (0 if not an escape code).
size_t match_rgss_escape(const std::string &s, size_t pos, bool &is_name_tag) noexcept {
    is_name_tag = false;
    if (pos + 1 >= s.size()) {
        return 0;
    }
    const char intro = s[pos];
    if (intro != '\\' && intro != '\x1B') {
        return 0;
    }
    const unsigned char next = (unsigned char)s[pos + 1];

    // Escaped backslash or double escape
    if (next == (unsigned char)intro) {
        return 2;
    }

    // Yanfly / VXA speaker name tag: \n<...> or \N<...>
    if ((next == 'n' || next == 'N') && pos + 2 < s.size() && s[pos + 2] == '<') {
        size_t i = pos + 3;
        const size_t limit = std::min(s.size(), pos + 3 + 128);
        while (i < limit && s[i] != '>' && s[i] != '\r' && s[i] != '\n') {
            ++i;
        }
        if (i < limit && s[i] == '>' && i > pos + 3) {
            is_name_tag = true;
            return i - pos + 1;
        }
    }

    // Parameterized bracketed code: \[A-Za-z_][A-Za-z0-9_]*\[[^\]\r\n]*\]
    if (is_ascii_alpha(next) || next == '_') {
        size_t i = pos + 2;
        while (i < s.size() && (is_ascii_alnum((unsigned char)s[i]) || s[i] == '_')) {
            ++i;
        }
        if (i < s.size() && s[i] == '[') {
            size_t j = i + 1;
            const size_t limit = std::min(s.size(), i + 1 + 128);
            while (j < limit && s[j] != ']' && s[j] != '\r' && s[j] != '\n') {
                ++j;
            }
            if (j < limit && s[j] == ']') {
                return j - pos + 1;
            }
        }
        // No-arg \G / \g (currency unit) when not part of a longer identifier
        if ((next == 'G' || next == 'g') && i == pos + 2
            && (i >= s.size() || (!is_ascii_alnum((unsigned char)s[i]) && s[i] != '_' && s[i] != '['))) {
            return 2;
        }
        return 0;
    }

    // Single-symbol no-arg RGSS control codes: \$ \. \| \! \> \< \^ \{ \}
    if (next == '$' || next == '.' || next == '|' || next == '!'
        || next == '>' || next == '<' || next == '^' || next == '{' || next == '}') {
        return 2;
    }

    return 0;
}

bool translate_text_impl(const HookState &state, const std::string &input, std::string &output, int depth);

bool translate_segment(const HookState &state, const std::string &segment, std::string &out, int depth) {
    if (segment.empty() || depth > kMaxRecursionDepth) {
        return false;
    }
    if (is_already_translated(state, segment)) {
        return false;
    }
    if (lookup_direct(state, segment, out)) {
        return true;
    }

    size_t core_start = 0;
    size_t core_end = 0;
    split_edge_whitespace(segment, core_start, core_end);
    if (core_start < core_end && (core_start > 0 || core_end < segment.size())) {
        const std::string core = segment.substr(core_start, core_end - core_start);
        if (is_already_translated(state, core)) {
            return false;
        }
        std::string mapped;
        if (lookup_direct(state, core, mapped)) {
            out = segment.substr(0, core_start) + mapped + segment.substr(core_end);
            return out != segment;
        }
    }

    const size_t close_len = match_leading_close_brackets(segment);
    if (close_len > 0 && close_len < segment.size()) {
        const std::string rest = segment.substr(close_len);
        std::string rest_out;
        if (translate_text_impl(state, rest, rest_out, depth + 1)) {
            out = segment.substr(0, close_len) + rest_out;
            return out != segment;
        }
    }

    return translate_text_impl(state, segment, out, depth + 1);
}

bool translate_with_escapes(const HookState &state, const std::string &text, std::string &out, int depth) {
    if (text.empty() || depth > kMaxRecursionDepth) {
        return false;
    }
    bool found_escape = false;
    bool changed = false;
    std::string result;
    result.reserve(text.size() + 16);

    size_t plain_start = 0;
    size_t pos = 0;
    while (pos < text.size()) {
        bool is_name_tag = false;
        const size_t esc_len = match_rgss_escape(text, pos, is_name_tag);
        if (esc_len == 0) {
            ++pos;
            continue;
        }
        found_escape = true;
        if (pos > plain_start) {
            const std::string seg = text.substr(plain_start, pos - plain_start);
            std::string seg_out;
            if (translate_segment(state, seg, seg_out, depth + 1)) {
                result.append(seg_out);
                changed = true;
            } else {
                result.append(seg);
            }
        }
        if (is_name_tag && esc_len > 4) {
            // Translate speaker name inside \n<speaker> if mapped
            const std::string speaker = text.substr(pos + 3, esc_len - 4);
            std::string sp_out;
            if (translate_speaker_impl(state, speaker, sp_out)) {
                result.append(text, pos, 3);
                result.append(sp_out);
                result.push_back('>');
                changed = true;
            } else {
                result.append(text, pos, esc_len);
            }
        } else {
            result.append(text, pos, esc_len);
        }
        pos += esc_len;
        plain_start = pos;
    }

    if (!found_escape) {
        return false;
    }
    if (plain_start < text.size()) {
        const std::string seg = text.substr(plain_start);
        std::string seg_out;
        if (translate_segment(state, seg, seg_out, depth + 1)) {
            result.append(seg_out);
            changed = true;
        } else {
            result.append(seg);
        }
    }
    if (changed) {
        out = std::move(result);
        return true;
    }
    return false;
}

bool translate_prefixed(const HookState &state, const std::string &core, std::string &out, int depth) {
    if (core.empty() || depth > kMaxRecursionDepth) {
        return false;
    }
    const size_t box_len = match_box_prefix(core, 0);
    if (core.size() > box_len + 6 && core.compare(box_len, 3, kBracketOpen) == 0) {
        const size_t close_pos = core.find(kBracketClose, box_len + 3);
        if (close_pos != std::string::npos && close_pos > box_len + 3) {
            const std::string speaker = core.substr(box_len + 3, close_pos - (box_len + 3));
            if (speaker.find(kBracketOpen) == std::string::npos) {
                const std::string full_tag = core.substr(0, close_pos + 3);
                const std::string body = core.substr(close_pos + 3);
                std::string tag_out = full_tag;
                bool tag_changed = false;
                if (!is_already_translated(state, full_tag)) {
                    std::string direct_tag;
                    std::string sp_out;
                    if (lookup_direct(state, full_tag, direct_tag)) {
                        tag_out = direct_tag;
                        tag_changed = true;
                    } else if (translate_speaker_impl(state, speaker, sp_out)) {
                        tag_out = core.substr(0, box_len) + kBracketOpen + sp_out + kBracketClose;
                        tag_changed = (tag_out != full_tag);
                    } else if (translate_with_escapes(state, speaker, sp_out, depth + 1)) {
                        tag_out = core.substr(0, box_len) + kBracketOpen + sp_out + kBracketClose;
                        tag_changed = (tag_out != full_tag);
                    }
                }
                std::string body_out = body;
                bool body_changed = false;
                if (!body.empty() && translate_text_impl(state, body, body_out, depth + 1)) {
                    body_changed = true;
                }
                if (tag_changed || body_changed) {
                    out = tag_out + body_out;
                    return out != core;
                }
                return false;
            }
        }
    }
    if (box_len > 0 && box_len < core.size()) {
        const std::string body = core.substr(box_len);
        std::string body_out;
        if (translate_text_impl(state, body, body_out, depth + 1)) {
            out = core.substr(0, box_len) + body_out;
            return out != core;
        }
    }
    return false;
}

bool translate_multiline(const HookState &state, const std::string &core, std::string &out, int depth) {
    if (depth > kMaxRecursionDepth || core.find('\n') == std::string::npos) {
        return false;
    }
    bool changed = false;
    std::string result;
    result.reserve(core.size() + 16);

    size_t start = 0;
    while (start <= core.size()) {
        size_t nl = core.find('\n', start);
        const bool has_nl = (nl != std::string::npos);
        size_t end = has_nl ? nl : core.size();
        const bool has_cr = (end > start && core[end - 1] == '\r');
        const size_t line_end = has_cr ? end - 1 : end;
        const std::string line = core.substr(start, line_end - start);

        if (!line.empty()) {
            std::string line_out;
            if (translate_text_impl(state, line, line_out, depth + 1)) {
                result.append(line_out);
                changed = true;
            } else {
                result.append(line);
            }
        }
        if (has_cr) {
            result.push_back('\r');
        }
        if (has_nl) {
            result.push_back('\n');
            start = nl + 1;
        } else {
            break;
        }
    }

    if (changed) {
        out = std::move(result);
        return true;
    }
    return false;
}

bool translate_text_impl(const HookState &state, const std::string &input, std::string &output, int depth) {
    if (!state.active || input.empty() || depth > kMaxRecursionDepth) {
        return false;
    }
    if (is_already_translated(state, input)) {
        return false;
    }
    if (lookup_direct(state, input, output)) {
        return true;
    }

    size_t core_start = 0;
    size_t core_end = 0;
    split_edge_whitespace(input, core_start, core_end);
    if (core_start >= core_end) {
        return false;
    }
    const bool has_ws = (core_start > 0 || core_end < input.size());
    const std::string leading = has_ws ? input.substr(0, core_start) : std::string();
    const std::string core = has_ws ? input.substr(core_start, core_end - core_start) : input;
    const std::string trailing = has_ws ? input.substr(core_end) : std::string();

    if (has_ws) {
        if (is_already_translated(state, core)) {
            return false;
        }
        std::string mapped;
        if (lookup_direct(state, core, mapped)) {
            output = leading + mapped + trailing;
            return output != input;
        }
    }

    std::string core_out;
    if (translate_prefixed(state, core, core_out, depth)) {
        output = leading + core_out + trailing;
        return output != input;
    }

    const bool has_newline = (core.find('\n') != std::string::npos);
    if (has_newline) {
        // Prefer per-line resolution first so lines containing exact escape-coded keys match whole-line
        // before splitting across lines; fall back to cross-line escape segmentation if no line matched.
        if (translate_multiline(state, core, core_out, depth)) {
            output = leading + core_out + trailing;
            return output != input;
        }
        if (translate_with_escapes(state, core, core_out, depth)) {
            output = leading + core_out + trailing;
            return output != input;
        }
    } else {
        if (translate_with_escapes(state, core, core_out, depth)) {
            output = leading + core_out + trailing;
            return output != input;
        }
    }

    return false;
}

bool lookup_scoped_by_id(
    const HookState &state,
    const std::string &file,
    const std::string &id,
    std::string &out
) {
    if (!state.active || state.by_id_scoped.empty() || file.empty() || id.empty()) {
        return false;
    }
    const std::string norm_file = normalize_file_path(file);
    if (is_disallowed_file_path(norm_file)) {
        return false;
    }
    const std::string norm_id = ascii_lower(trim_ascii(id));
    if (norm_id.empty()) {
        return false;
    }
    const std::string norm_file_lower = ascii_lower(norm_file);
    std::string scoped_key;
    scoped_key.reserve(norm_file_lower.size() + 1 + norm_id.size());
    scoped_key.append(norm_file_lower);
    scoped_key.push_back('\0');
    scoped_key.append(norm_id);

    auto it = state.by_id_scoped.find(scoped_key);
    if (it != state.by_id_scoped.end()) {
        out = it->second;
        return true;
    }

    const std::string basename = extract_basename_lower(norm_file_lower);
    if (!is_disallowed_file_path(basename)) {
        std::string base_key;
        base_key.reserve(basename.size() + 1 + norm_id.size());
        base_key.append(basename);
        base_key.push_back('\0');
        base_key.append(norm_id);

        if (state.by_id_basename_ambiguous.find(base_key) == state.by_id_basename_ambiguous.end()) {
            auto base_it = state.by_id_basename.find(base_key);
            if (base_it != state.by_id_basename.end()) {
                out = base_it->second;
                return true;
            }
        }
    }
    return false;
}

void record_translated_value(
    std::unordered_set<std::string> &translated_values,
    const std::string &val,
    const std::string *source_key
) {
    translated_values.insert(val);
    const std::string norm_val = normalize_crlf(val);
    if (norm_val != val) {
        translated_values.insert(norm_val);
    }
    if (norm_val.find('\n') == std::string::npos) {
        return;
    }
    // Also record individual translated lines of multi-line values (when they differ
    // from the source lines) so split 101/401 event lines stay idempotent at runtime.
    std::unordered_set<std::string> source_lines;
    if (source_key != nullptr) {
        const std::string norm_key = normalize_crlf(*source_key);
        size_t pos = 0;
        while (pos <= norm_key.size()) {
            const size_t nl = norm_key.find('\n', pos);
            const size_t end = (nl == std::string::npos) ? norm_key.size() : nl;
            source_lines.insert(norm_key.substr(pos, end - pos));
            if (nl == std::string::npos) break;
            pos = nl + 1;
        }
    }
    size_t pos = 0;
    while (pos <= norm_val.size()) {
        const size_t nl = norm_val.find('\n', pos);
        const size_t end = (nl == std::string::npos) ? norm_val.size() : nl;
        const std::string line = norm_val.substr(pos, end - pos);
        if (line.size() >= 2 && source_lines.find(line) == source_lines.end()) {
            translated_values.insert(line);
        }
        if (nl == std::string::npos) break;
        pos = nl + 1;
    }
}

} // namespace

extern "C" bool retrom_text_hook_font_priority(void) noexcept {
    return g_font_priority.load(std::memory_order_relaxed);
}

namespace retrom_text_hook {

void reset() noexcept {
    g_active.store(false, std::memory_order_relaxed);
    g_font_priority.store(false, std::memory_order_relaxed);
    HookState empty;
    g_state = std::move(empty);
}

bool load_from_bytes(const uint8_t *data, size_t size) noexcept {
    if (data == nullptr || size < kMinPayloadBytes || size > kMaxPayloadBytes) {
        reset();
        return false;
    }
    if (std::memcmp(data, kMagic, sizeof(kMagic)) != 0) {
        reset();
        return false;
    }
    const uint32_t version = read_u32_le(data + 8);
    if (version != kVersion) {
        reset();
        return false;
    }
    const uint32_t flags = read_u32_le(data + 12);
    const bool want_font_priority = (flags & kFlagFontPriority) != 0;

    size_t pos = 16;
    std::vector<std::pair<std::string, std::string>> raw_speakers;
    std::vector<std::pair<std::string, std::string>> raw_by_id;
    std::vector<std::pair<std::string, std::string>> raw_by_text;
    if (!read_section(data, size, pos, raw_speakers)
        || !read_section(data, size, pos, raw_by_id)
        || !read_section(data, size, pos, raw_by_text)
        || pos != size) {
        reset();
        return false;
    }

    HookState next;
    next.speakers.reserve(raw_speakers.size());
    next.by_text.reserve(raw_by_text.size());
    next.translated_values.reserve(raw_speakers.size() + raw_by_id.size() + raw_by_text.size());

    for (size_t i = 0; i < raw_speakers.size(); ++i) {
        const std::string &key = raw_speakers[i].first;
        const std::string &val = raw_speakers[i].second;
        if (key.empty() || val.empty() || val == key || val.find('\0') != std::string::npos) {
            continue;
        }
        next.speakers.emplace(key, val);
        if (key.find("\r\n") != std::string::npos) {
            next.speakers.emplace(normalize_crlf(key), val);
        }
        record_translated_value(next.translated_values, val, &key);
    }

    // Sort by_id keys so deterministic tie-breaking matches other Retrom cores.
    std::sort(
        raw_by_id.begin(),
        raw_by_id.end(),
        [](const std::pair<std::string, std::string> &a, const std::pair<std::string, std::string> &b) {
            return a.first < b.first;
        }
    );
    std::unordered_map<std::string, std::string> basename_owner;
    for (size_t i = 0; i < raw_by_id.size(); ++i) {
        const std::string &key = raw_by_id[i].first;
        const std::string &val = raw_by_id[i].second;
        if (val.empty() || val.find('\0') != std::string::npos) {
            continue;
        }
        const size_t sep = key.find('\0');
        if (sep == std::string::npos) {
            continue;
        }
        const std::string norm_file = normalize_file_path(key.substr(0, sep));
        if (is_disallowed_file_path(norm_file)) {
            continue;
        }
        const std::string norm_id = ascii_lower(trim_ascii(key.substr(sep + 1)));
        if (norm_id.empty()) {
            continue;
        }
        const std::string norm_file_lower = ascii_lower(norm_file);
        std::string scoped_key;
        scoped_key.reserve(norm_file_lower.size() + 1 + norm_id.size());
        scoped_key.append(norm_file_lower);
        scoped_key.push_back('\0');
        scoped_key.append(norm_id);

        next.by_id_scoped.emplace(scoped_key, val);

        const std::string basename = extract_basename_lower(norm_file_lower);
        if (!is_disallowed_file_path(basename)) {
            std::string base_key;
            base_key.reserve(basename.size() + 1 + norm_id.size());
            base_key.append(basename);
            base_key.push_back('\0');
            base_key.append(norm_id);

            auto owner_it = basename_owner.find(base_key);
            if (owner_it == basename_owner.end()) {
                basename_owner.emplace(base_key, norm_file_lower);
                next.by_id_basename.emplace(base_key, val);
            } else if (owner_it->second != norm_file_lower) {
                next.by_id_basename_ambiguous.insert(base_key);
                next.by_id_basename.erase(base_key);
            }
        }

        record_translated_value(next.translated_values, val, nullptr);
    }

    for (size_t i = 0; i < raw_by_text.size(); ++i) {
        const std::string &key = raw_by_text[i].first;
        const std::string &val = raw_by_text[i].second;
        if (key.empty() || val.empty() || val == key || val.find('\0') != std::string::npos) {
            continue;
        }
        next.by_text.emplace(key, val);
        if (key.find("\r\n") != std::string::npos) {
            next.by_text.emplace(normalize_crlf(key), val);
        }
        record_translated_value(next.translated_values, val, &key);
    }

    next.active = !next.speakers.empty() || !next.by_id_scoped.empty() || !next.by_text.empty();
    next.font_priority = next.active && want_font_priority;

    g_state = std::move(next);
    g_active.store(g_state.active, std::memory_order_relaxed);
    g_font_priority.store(g_state.font_priority, std::memory_order_relaxed);
    return g_state.active;
}

bool load_from_file(const char *path) noexcept {
    if (path == nullptr || path[0] == '\0') {
        reset();
        return false;
    }
    std::FILE *fp = std::fopen(path, "rb");
    if (fp == nullptr) {
        reset();
        return false;
    }
    std::vector<uint8_t> bytes;
    uint8_t chunk[65536];
    for (;;) {
        const size_t n = std::fread(chunk, 1, sizeof(chunk), fp);
        if (n > 0) {
            if (bytes.size() + n > kMaxPayloadBytes) {
                std::fclose(fp);
                reset();
                return false;
            }
            bytes.insert(bytes.end(), chunk, chunk + n);
        }
        if (n < sizeof(chunk)) {
            if (std::ferror(fp)) {
                std::fclose(fp);
                reset();
                return false;
            }
            break;
        }
    }
    std::fclose(fp);
    if (bytes.size() < kMinPayloadBytes) {
        reset();
        return false;
    }
    return load_from_bytes(bytes.data(), bytes.size());
}

void init_from_env() noexcept {
    const char *path = std::getenv("RETROM_TEXT_HOOK_PATH");
    if (path == nullptr || path[0] == '\0') {
        reset();
        return;
    }
    load_from_file(path);
}

bool is_active() noexcept {
    return g_active.load(std::memory_order_relaxed);
}

bool font_priority() noexcept {
    return g_font_priority.load(std::memory_order_relaxed);
}

bool translate_text(const std::string &input, std::string &output) noexcept {
    return translate_text_impl(g_state, input, output, 0);
}

bool translate_speaker(const std::string &input, std::string &output) noexcept {
    return translate_speaker_impl(g_state, input, output);
}

bool translate_id(
    const std::string &file,
    const std::string &id,
    const std::string &fallback,
    std::string &output
) noexcept {
    if (!g_state.active) {
        return false;
    }
    std::string mapped;
    if (lookup_scoped_by_id(g_state, file, id, mapped)) {
        if (mapped != fallback) {
            output = std::move(mapped);
            return true;
        }
        return false;
    }
    return translate_text_impl(g_state, fallback, output, 0);
}

void record_translated_value(
    std::unordered_set<std::string> &translated_values,
    const std::string &val,
    const std::string *source_key
) {
    translated_values.insert(val);
    const std::string norm_val = normalize_crlf(val);
    if (norm_val != val) {
        translated_values.insert(norm_val);
    }
    if (norm_val.find('\n') == std::string::npos) {
        return;
    }
    // Also record individual translated lines of multi-line values (when they differ
    // from the source lines) so split 101/401 event lines stay idempotent at runtime.
    std::unordered_set<std::string> source_lines;
    if (source_key != nullptr) {
        const std::string norm_key = normalize_crlf(*source_key);
        size_t pos = 0;
        while (pos <= norm_key.size()) {
            const size_t nl = norm_key.find('\n', pos);
            const size_t end = (nl == std::string::npos) ? norm_key.size() : nl;
            source_lines.insert(norm_key.substr(pos, end - pos));
            if (nl == std::string::npos) break;
            pos = nl + 1;
        }
    }
    size_t pos = 0;
    while (pos <= norm_val.size()) {
        const size_t nl = norm_val.find('\n', pos);
        const size_t end = (nl == std::string::npos) ? norm_val.size() : nl;
        const std::string line = norm_val.substr(pos, end - pos);
        if (line.size() >= 2 && source_lines.find(line) == source_lines.end()) {
            translated_values.insert(line);
        }
        if (nl == std::string::npos) break;
        pos = nl + 1;
    }
}

} // namespace retrom_text_hook

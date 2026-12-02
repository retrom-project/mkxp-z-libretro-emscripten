"""Regressions for the mkxp-z C editor mailbox, source patcher, and RGSS1/2/3 Ruby editor."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path


RECIPE = Path(__file__).resolve().parent
ROOT = RECIPE.parents[1]


def load_patcher():
    spec = importlib.util.spec_from_file_location("patch_game_editor", RECIPE / "patch-game-editor.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compile_status_lib(directory: str) -> ctypes.CDLL:
    output = Path(directory) / "status.so"
    subprocess.run([
        "cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
        str(RECIPE / "runtime-status.c"), "-o", str(output),
    ], check=True, capture_output=True)
    lib = ctypes.CDLL(str(output))
    lib.runtime_editor_submit.argtypes = [ctypes.c_char_p]
    lib.runtime_editor_submit.restype = ctypes.c_int
    lib.runtime_editor_poll.restype = ctypes.c_int
    lib.runtime_editor_response_buffer.restype = ctypes.c_char_p
    lib.runtime_editor_response_length.restype = ctypes.c_uint32
    lib.runtime_editor_reset.restype = None
    lib.runtime_editor_has_pending.restype = ctypes.c_bool
    lib.runtime_editor_is_running.restype = ctypes.c_bool
    lib.runtime_editor_pending_seq.restype = ctypes.c_uint32
    lib.runtime_editor_claim_seq.restype = ctypes.c_uint32
    lib.runtime_editor_claimed_data.restype = ctypes.c_char_p
    lib.runtime_editor_claimed_length.restype = ctypes.c_uint32
    lib.runtime_editor_finish_seq.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_bool]
    lib.runtime_editor_finish_seq.restype = None
    lib.runtime_editor_abort_claimed.argtypes = [ctypes.c_uint32]
    lib.runtime_editor_abort_claimed.restype = None
    lib.runtime_editor_abort_pending_seq.argtypes = [ctypes.c_uint32]
    lib.runtime_editor_abort_pending_seq.restype = None
    lib.runtime_editor_abort_all.restype = None
    return lib


class MkxpGameEditorTests(unittest.TestCase):
    def test_editor_mailbox_lifecycle_bounds_and_abort(self):
        with tempfile.TemporaryDirectory() as directory:
            lib = compile_status_lib(directory)
            self.assertEqual(lib.runtime_editor_poll(), 0)
            self.assertFalse(lib.runtime_editor_has_pending())
            self.assertEqual(lib.runtime_editor_pending_seq(), 0)
            self.assertEqual(lib.runtime_editor_submit(b""), 0)
            self.assertEqual(lib.runtime_editor_submit(b"x" * 16385), 0)

            payload = b'{"type":"EDITOR_CATEGORIES","body":{}}'
            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            self.assertTrue(lib.runtime_editor_has_pending())
            seq1 = lib.runtime_editor_pending_seq()
            self.assertGreater(seq1, 0)
            self.assertEqual(lib.runtime_editor_submit(payload), 0)
            self.assertEqual(lib.runtime_editor_poll(), 0)

            claimed1 = lib.runtime_editor_claim_seq()
            self.assertEqual(claimed1, seq1)
            self.assertTrue(lib.runtime_editor_is_running())
            self.assertFalse(lib.runtime_editor_has_pending())
            self.assertEqual(lib.runtime_editor_pending_seq(), 0)
            self.assertEqual(lib.runtime_editor_claim_seq(), 0)
            self.assertEqual(lib.runtime_editor_claimed_length(), len(payload))
            self.assertEqual(lib.runtime_editor_claimed_data(), payload)
            self.assertEqual(lib.runtime_editor_submit(payload), 0)

            reply = b'{"type":"EDITOR_CATEGORIES_RESULT","body":{"categories":[]}}'
            # Stale/zero seq finish or abort is ignored
            lib.runtime_editor_finish_seq(0, reply, len(reply), True)
            lib.runtime_editor_finish_seq(seq1 + 99, reply, len(reply), True)
            lib.runtime_editor_abort_claimed(0)
            lib.runtime_editor_abort_claimed(seq1 + 99)
            lib.runtime_editor_abort_pending_seq(seq1)
            self.assertTrue(lib.runtime_editor_is_running())
            self.assertEqual(lib.runtime_editor_poll(), 0)

            lib.runtime_editor_finish_seq(seq1, reply, len(reply), True)
            self.assertFalse(lib.runtime_editor_is_running())
            self.assertEqual(lib.runtime_editor_poll(), 1)
            self.assertEqual(lib.runtime_editor_response_length(), len(reply))
            self.assertEqual(lib.runtime_editor_response_buffer(), reply)
            lib.runtime_editor_reset()
            self.assertEqual(lib.runtime_editor_poll(), 0)

            # Maximum 256 KiB response succeeds; 256 KiB + 1 is rejected cleanly
            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            seq2 = lib.runtime_editor_claim_seq()
            self.assertGreater(seq2, seq1)
            max_ok = b"a" * 262144
            lib.runtime_editor_finish_seq(seq2, max_ok, len(max_ok), True)
            self.assertEqual(lib.runtime_editor_poll(), 1)
            self.assertEqual(lib.runtime_editor_response_length(), 262144)
            lib.runtime_editor_reset()

            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            seq3 = lib.runtime_editor_claim_seq()
            self.assertGreater(seq3, seq2)
            huge = b"a" * 262145
            lib.runtime_editor_finish_seq(seq3, huge, len(huge), True)
            self.assertEqual(lib.runtime_editor_poll(), -1)
            self.assertIn(b"RPG_GAME_EDITOR_TOO_LARGE", lib.runtime_editor_response_buffer())
            lib.runtime_editor_reset()

            # Stale seq cannot abort a newer pending or running request; matching seq/abort_all can
            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            seq4 = lib.runtime_editor_pending_seq()
            self.assertGreater(seq4, seq3)
            lib.runtime_editor_abort_claimed(seq3)
            lib.runtime_editor_abort_claimed(seq4)
            lib.runtime_editor_abort_pending_seq(seq3)
            self.assertTrue(lib.runtime_editor_has_pending())
            self.assertEqual(lib.runtime_editor_poll(), 0)
            lib.runtime_editor_abort_pending_seq(seq4)
            self.assertFalse(lib.runtime_editor_has_pending())
            self.assertEqual(lib.runtime_editor_poll(), -1)
            self.assertIn(b"RPG_GAME_EDITOR_UNAVAILABLE", lib.runtime_editor_response_buffer())
            lib.runtime_editor_reset()

            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            seq5 = lib.runtime_editor_claim_seq()
            self.assertTrue(lib.runtime_editor_is_running())
            lib.runtime_editor_abort_claimed(seq4)
            self.assertTrue(lib.runtime_editor_is_running())
            lib.runtime_editor_abort_claimed(seq5)
            self.assertFalse(lib.runtime_editor_is_running())
            self.assertEqual(lib.runtime_editor_poll(), -1)
            self.assertIn(b"RPG_GAME_EDITOR_UNAVAILABLE", lib.runtime_editor_response_buffer())
            lib.runtime_editor_reset()

            # Teardown abort_all wakes both pending and running waiters
            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            lib.runtime_editor_abort_all()
            self.assertFalse(lib.runtime_editor_has_pending())
            self.assertEqual(lib.runtime_editor_poll(), -1)
            self.assertIn(b"RPG_GAME_EDITOR_UNAVAILABLE", lib.runtime_editor_response_buffer())
            lib.runtime_editor_reset()

            self.assertEqual(lib.runtime_editor_submit(payload), 1)
            self.assertGreater(lib.runtime_editor_claim_seq(), 0)
            lib.runtime_editor_abort_all()
            self.assertFalse(lib.runtime_editor_is_running())
            self.assertEqual(lib.runtime_editor_poll(), -1)
            self.assertIn(b"RPG_GAME_EDITOR_UNAVAILABLE", lib.runtime_editor_response_buffer())

    def test_patcher_applies_to_pristine_sources_and_fails_closed_on_drift(self):
        patcher = load_patcher()
        script_bytes = (RECIPE / "game-editor.rb").read_bytes()
        cases = (
            ("mkxp-z/binding-sandbox/sandbox.h", patcher.patch_sandbox_h),
            ("mkxp-z/binding-sandbox/sandbox.cpp", patcher.patch_sandbox_cpp),
            ("mkxp-z/binding-sandbox/binding-util.h", patcher.patch_binding_util_h),
            ("mkxp-z/binding-sandbox/binding-util.cpp", lambda src: patcher.patch_binding_util_cpp(src, script_bytes)),
            ("mkxp-z/src/core.cpp", patcher.patch_core_cpp),
        )
        patched_map = {}
        for relative, fn in cases:
            with self.subTest(file=relative):
                source = (ROOT / relative).read_text(encoding="utf-8")
                patched = fn(source)
                patched_map[relative] = patched
                self.assertNotEqual(patched, source)
                with self.assertRaisesRegex(ValueError, "MKXP_GAME_EDITOR_SOURCE_INVALID"):
                    fn(patched)
                with self.assertRaisesRegex(ValueError, "MKXP_GAME_EDITOR_SOURCE_INVALID"):
                    fn("// drifted source\n")

        # Verify syntax transform disable wraps only rb_eval_string and resets before dispatch + in rescue
        util_cpp = patched_map["mkxp-z/binding-sandbox/binding-util.cpp"]
        run_func = util_cpp.split("static VALUE run_editor_func", 1)[1].split("static VALUE run_editor_rescue", 1)[0]
        self.assertLess(run_func.index("disable_syntax_transform_for_next_eval"), run_func.index("rb_eval_string"))
        self.assertLess(run_func.index("rb_eval_string"), run_func.index("reset_syntax_transform_for_next_eval"))
        self.assertLess(run_func.index("reset_syntax_transform_for_next_eval"), run_func.index('"dispatch"'))
        rescue_func = util_cpp.split("static VALUE run_editor_rescue", 1)[1].split("void _sandbox_yield_run_editor", 1)[0]
        self.assertIn("reset_syntax_transform_for_next_eval", rescue_func)
        # Verify nested SANDBOX_YIELD guard, paused in-flight pumping, and disarm-before-publish ordering
        self.assertIn("if (sb().in_editor_call)", patched_map["mkxp-z/binding-sandbox/binding-util.h"])
        self.assertIn("runtime_editor_is_running()", patched_map["mkxp-z/src/core.cpp"])
        coro_op = util_cpp.split("void _sandbox_yield_run_editor::operator()()", 1)[1].split("void _sandbox_yield_run_editor::end()", 1)[0]
        self.assertLess(coro_op.index("claimed_seq = 0;"), coro_op.index("runtime_editor_finish_seq("))

    def test_ruby_editor_supports_xp_vx_vxace_and_structured_variables(self):
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
require "json"
load ARGV[0]

def assert_eq(actual, expected, msg = "")
  raise "ASSERT_EQ FAILED #{msg}: expected #{expected.inspect}, got #{actual.inspect}" unless actual == expected
end

def call_editor(ver, type, body = {})
  raw = MkxpRuntimeEditor.dispatch(JSON.generate({ "type" => type, "body" => body }), ver)
  JSON.parse(raw)
end

# 1. JSON parser/serializer edge cases (UTF-8, surrogate pair emoji, control escapes)
parsed = MkxpRuntimeEditor::Json.parse('{"text":"你好\uD83D\uDE00\n\t\"\\\\","num":-3.5,"int":42,"ok":true,"no":false,"nil":null}')
assert_eq(parsed["text"], "你好😀\n\t\"\\", "json utf8+surrogate")
assert_eq(parsed["num"], -3.5, "json float")
assert_eq(parsed["int"], 42, "json int")
dumped = MkxpRuntimeEditor::Json.dump(parsed)
assert_eq(JSON.parse(dumped), parsed, "json roundtrip")

# Common fake RGSS structs
FakeData = Struct.new(:id, :name, :final_level, :max_level, :zero_hp)
FakeSystem = Struct.new(:variables, :switches)
FakeMapInfo = Struct.new(:name)
FakeCond = Struct.new(:self_switch_valid, :self_switch_ch)
FakeGraphic = Struct.new(:tile_id, :character_name)
FakeCmd = Struct.new(:code, :parameters)
FakePage = Struct.new(:condition, :graphic, :list)
FakeEvent = Struct.new(:id, :name, :x, :y, :pages)
FakeMap = Struct.new(:events)

class FakeGameMap
  attr_accessor :need_refresh
  def initialize(map_id, map)
    @map_id = map_id
    @map = map
    @need_refresh = false
  end
  def map_id; @map_id; end
  def set_map_id(v); @map_id = v; end
end

class FakeSwitches
  def initialize; @d = []; end
  def [](i); @d[i] || false; end
  def []=(i, v); @d[i] = v; end
end

class FakeVariables
  def initialize; @d = []; end
  def [](i); @d[i].nil? ? 0 : @d[i]; end
  def []=(i, v); @d[i] = v; end
end

class FakeSelfSwitches
  def initialize; @d = {}; end
  def [](k); @d[k] == true; end
  def []=(k, v); @d[k] = v; end
end

class FakePlayer
  attr_reader :refreshed
  def initialize; @refreshed = 0; end
  def refresh; @refreshed += 1; end
end

# Shared maps for load_data stub
$loaded_paths = []
$fake_files = {}
module Kernel
  def load_data(path)
    $loaded_paths << path
    $fake_files.fetch(path)
  end
end

# --- RGSS 1 (XP) ---
class XpActor
  attr_reader :id, :name, :hp, :sp, :level, :exp, :maxhp, :maxsp, :str, :dex, :agi, :int, :class_id
  def initialize(id, name, class_id = 1)
    @id = id; @name = name; @class_id = class_id
    @hp = 50; @sp = 20; @level = 3; @exp = 120
    @maxhp = 100; @maxsp = 40; @str = 12; @dex = 11; @agi = 10; @int = 9
    @skills = []; @states = []
  end
  def hp=(v); @hp = [[v, @maxhp].min, 0].max; end
  def sp=(v); @sp = [[v, @maxsp].min, 0].max; end
  def level=(v); @level = [[v, 99].min, 1].max; end
  def exp=(v); @exp = [[v, 9999999].min, 0].max; end
  def maxhp=(v); @maxhp = [[v, 999999].min, 1].max; @hp = [@hp, @maxhp].min; end
  def maxsp=(v); @maxsp = [[v, 9999].min, 0].max; @sp = [@sp, @maxsp].min; end
  def str=(v); @str = [[v, 999].min, 1].max; end
  def dex=(v); @dex = [[v, 999].min, 1].max; end
  def agi=(v); @agi = [[v, 999].min, 1].max; end
  def int=(v); @int = [[v, 999].min, 1].max; end
  def skill_learn?(skill_id); raise "XP expects int" unless skill_id.is_a?(Integer); @skills.include?(skill_id); end
  def learn_skill(id); @skills << id unless @skills.include?(id); end
  def forget_skill(id); @skills.delete(id); end
  def state?(id); @states.include?(id); end
  def add_state(id); return if id == 3; @states << id unless @states.include?(id); end # 3 is immune
  def remove_state(id); @states.delete(id); end
  def class_id=(cid); @class_id = cid; end
end

class XpParty
  attr_reader :actors, :gold
  def initialize(actors)
    @actors = actors; @gold = 100
    @items = {}; @weapons = {}; @armors = {}
  end
  def gain_gold(n); @gold = [[@gold + n, 0].max, 9999999].min; end
  def item_number(id); @items[id] || 0; end
  def weapon_number(id); @weapons[id] || 0; end
  def armor_number(id); @armors[id] || 0; end
  def gain_item(id, n); @items[id] = [[item_number(id) + n, 0].max, 99].min; end
  def gain_weapon(id, n); @weapons[id] = [[weapon_number(id) + n, 0].max, 99].min; end
  def gain_armor(id, n); @armors[id] = [[armor_number(id) + n, 0].max, 99].min; end
  def add_actor(id); a = $game_actors[id]; @actors << a if @actors.size < 4 && !@actors.include?(a); end
  def remove_actor(id); @actors.delete($game_actors[id]); end
end

$data_system = FakeSystem.new(["", "", "Quest", "Struct"], ["", "", "Door"])
$data_items = [nil, FakeData.new(1, ""), FakeData.new(2, "Potion")]
$data_weapons = [nil, FakeData.new(1, "Sword")]
$data_armors = [nil, FakeData.new(1, "Shield")]
$data_skills = [nil, FakeData.new(1, ""), FakeData.new(2, "Heal")]
$data_states = [nil, FakeData.new(1, "KO", nil, nil, true), FakeData.new(2, "Poison", nil, nil, false), FakeData.new(3, "Immune", nil, nil, false)]
$data_classes = [nil, FakeData.new(1, "Fighter"), FakeData.new(2, "Mage")]
$data_actors = [nil, FakeData.new(1, "Alex", 99), FakeData.new(2, "Brian", 99), FakeData.new(3, "Carol", 99)]
$game_actors = [nil, XpActor.new(1, "Alex"), XpActor.new(2, "Brian"), XpActor.new(3, "Carol")]
$game_party = XpParty.new([$game_actors[1], $game_actors[2]])
$game_switches = FakeSwitches.new
$game_variables = FakeVariables.new
$game_self_switches = FakeSelfSwitches.new
$game_player = FakePlayer.new

xp_map1 = FakeMap.new({
  1 => FakeEvent.new(1, "Chest", 4, 5, [FakePage.new(FakeCond.new(true, "A"), FakeGraphic.new(0, ""), [FakeCmd.new(101, ["XP first line!"]), FakeCmd.new(0, [])])]),
  2 => FakeEvent.new(2, "Unused", 1, 1, [FakePage.new(FakeCond.new(false, "A"), FakeGraphic.new(0, ""), [FakeCmd.new(0, [])])])
})
xp_map2 = FakeMap.new({
  5 => FakeEvent.new(5, "Gate", 2, 3, [FakePage.new(FakeCond.new(true, "D"), FakeGraphic.new(0, "Door"), [FakeCmd.new(0, [])])])
})
$fake_files["Data/MapInfos.rxdata"] = { 1 => FakeMapInfo.new("Start"), 2 => FakeMapInfo.new("Cave") }
$fake_files["Data/Map002.rxdata"] = xp_map2
$game_map = FakeGameMap.new(0, xp_map1)

# Title screen (not ready)
cats = call_editor(1, "EDITOR_CATEGORIES")
assert_eq(cats["type"], "EDITOR_CATEGORIES_RESULT")
assert_eq(cats["body"]["categories"].length, 12)
err = call_editor(1, "EDITOR_ENTRIES", { "category" => "gold", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(err["type"], "ERROR")
assert_eq(err["body"]["code"], "RPG_GAME_EDITOR_NOT_READY")

# Enter map 1
$game_map.set_map_id(1)
res = call_editor(1, "EDITOR_SET", { "category" => "gold", "id" => "gold", "value" => 555 })
assert_eq(res["body"]["entry"]["value"], 555)
assert_eq($game_party.gold, 555)

# XP items / weapons / armors (named first!)
items = call_editor(1, "EDITOR_ENTRIES", { "category" => "items", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(items["body"]["entries"].map { |e| e["id"] }, ["2", "1"])
res = call_editor(1, "EDITOR_SET", { "category" => "items", "id" => "2", "value" => 7 })
assert_eq(res["body"]["entry"]["value"], 7)
assert_eq($game_map.need_refresh, true)
res = call_editor(1, "EDITOR_SET", { "category" => "weapons", "id" => "1", "value" => 3 })
assert_eq(res["body"]["entry"]["value"], 3)
res = call_editor(1, "EDITOR_SET", { "category" => "armors", "id" => "1", "value" => 4 })
assert_eq(res["body"]["entry"]["value"], 4)

# XP actor stats (sp, str, dex, agi, int)
res = call_editor(1, "EDITOR_SET", { "category" => "actors:1", "id" => "1:sp", "value" => 35 })
assert_eq(res["body"]["entry"]["value"], 35)
res = call_editor(1, "EDITOR_SET", { "category" => "actors:1", "id" => "1:str", "value" => 88 })
assert_eq(res["body"]["entry"]["value"], 88)

# XP skills (integer skill_id), states (excludes zero_hp, rejects immune), classes (rejects false)
res = call_editor(1, "EDITOR_SET", { "category" => "skills:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
states = call_editor(1, "EDITOR_ENTRIES", { "category" => "states:1", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(states["body"]["entries"].map { |e| e["id"] }, ["1:2", "1:3"], "XP excludes zero_hp state")
res = call_editor(1, "EDITOR_SET", { "category" => "states:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
imm = call_editor(1, "EDITOR_SET", { "category" => "states:1", "id" => "1:3", "value" => true })
assert_eq(imm["type"], "ERROR")
assert_eq(imm["body"]["code"], "RPG_GAME_EDITOR_UNAVAILABLE")
cls_bad = call_editor(1, "EDITOR_SET", { "category" => "classes:1", "id" => "1:1", "value" => false })
assert_eq(cls_bad["type"], "ERROR")
cls_ok = call_editor(1, "EDITOR_SET", { "category" => "classes:1", "id" => "1:2", "value" => true })
assert_eq(cls_ok["body"]["entry"]["value"], true)
assert_eq($game_actors[1].class_id, 2)

# XP party add, reorder via @actors swap, remove, prevent removing last
res = call_editor(1, "EDITOR_SET", { "category" => "party", "id" => "3", "value" => 3 })
assert_eq(res["body"]["entry"]["value"], 3)
res = call_editor(1, "EDITOR_SET", { "category" => "party", "id" => "3", "value" => 2 })
assert_eq(res["body"]["entry"]["value"], 2)
assert_eq($game_party.actors.map(&:id), [1, 3, 2])
assert_eq($game_player.refreshed, 1)
res = call_editor(1, "EDITOR_SET", { "category" => "party", "id" => "3", "value" => 0 })
assert_eq(res["body"]["entry"]["value"], 0)
call_editor(1, "EDITOR_SET", { "category" => "party", "id" => "2", "value" => 0 })
last_rem = call_editor(1, "EDITOR_SET", { "category" => "party", "id" => "1", "value" => 0 })
assert_eq(last_rem["type"], "ERROR")

# Structured variables (Array + Hash with symbol & string keys + nil + float + frozen + copy-on-write)
sibling = Object.new
orig_hash = { "score" => 2.5, :rank => 1, "empty" => nil, "obj" => sibling, "arr" => [10, 20].freeze }
$game_variables[3] = orig_hash
vars = call_editor(1, "EDITOR_ENTRIES", { "category" => "variables", "query" => "Struct", "offset" => 0, "limit" => 40 })
assert_eq(vars["body"]["entries"][0]["valueType"], "collection")
children = call_editor(1, "EDITOR_ENTRIES", { "category" => "variables:3", "query" => "", "offset" => 0, "limit" => 40 })
score_row = children["body"]["entries"].find { |e| e["label"] == "score" }
rank_row = children["body"]["entries"].find { |e| e["label"] == ":rank" }
empty_row = children["body"]["entries"].find { |e| e["label"] == "empty" }
obj_row = children["body"]["entries"].find { |e| e["label"] == "obj" }
arr_row = children["body"]["entries"].find { |e| e["label"] == "arr" }
assert_eq(empty_row["valueType"], "null")
assert_eq(obj_row["valueType"], "unsupported")
# Reorder hash before writing score!
$game_variables[3] = { :rank => 1, "obj" => sibling, "arr" => orig_hash["arr"], "score" => 2.5, "empty" => nil }
upd = call_editor(1, "EDITOR_SET", { "category" => "variables:3", "id" => score_row["id"], "value" => 9.75 })
assert_eq(upd["body"]["entry"]["value"], 9.75)
assert_eq($game_variables[3]["score"], 9.75)
assert_eq($game_variables[3]["obj"].equal?(sibling), true, "preserves sibling identity")
upd2 = call_editor(1, "EDITOR_SET", { "category" => "variables:3", "id" => rank_row["id"], "value" => 5 })
assert_eq(upd2["body"]["entry"]["value"], 5)
assert_eq($game_variables[3][:rank], 5)
# Frozen nested array entries are unsupported & non-writable
fchildren = call_editor(1, "EDITOR_ENTRIES", { "category" => arr_row["children"], "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(fchildren["body"]["entries"][0]["valueType"], "unsupported")
ferr = call_editor(1, "EDITOR_SET", { "category" => arr_row["children"], "id" => fchildren["body"]["entries"][0]["id"], "value" => 99 })
assert_eq(ferr["type"], "ERROR")

# XP self switches (code 101 first-line summary, on-demand Map002, reject unreferenced key)
maps = call_editor(1, "EDITOR_SELF_SWITCH_MAPS", { "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(maps["body"]["currentMapId"], 1)
assert_eq(maps["body"]["maps"].length, 2)
evs1 = call_editor(1, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(evs1["body"]["events"].length, 1)
assert_eq(evs1["body"]["events"][0]["pageUses"][0]["summary"], "首句：XP first line!")
$game_map.need_refresh = false
ss_ok = call_editor(1, "EDITOR_SELF_SWITCH_SET", { "mapId" => 1, "eventId" => 1, "key" => "A", "value" => true })
assert_eq(ss_ok["body"]["event"]["switches"]["A"], true)
assert_eq($game_map.need_refresh, true)
ss_bad = call_editor(1, "EDITOR_SELF_SWITCH_SET", { "mapId" => 1, "eventId" => 1, "key" => "B", "value" => true })
assert_eq(ss_bad["type"], "ERROR")
evs2 = call_editor(1, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 2, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(evs2["body"]["events"][0]["pageUses"][0]["summary"], "有图像，无事件指令")
assert_eq($loaded_paths.include?("Data/Map002.rxdata"), true)

# --- RGSS 2 (VX) ---
class VxActor
  attr_reader :id, :name, :hp, :mp, :level, :exp, :maxhp, :maxmp, :atk, :def, :spi, :agi, :class_id
  def initialize(id, name)
    @id = id; @name = name; @class_id = 1
    @hp = 60; @mp = 25; @level = 2; @exp = 80
    @maxhp = 120; @maxmp = 50; @atk = 15; @def = 14; @spi = 13; @agi = 12
    @skills = []; @states = []
  end
  def maxhp_limit; 9999; end
  def hp=(v); @hp = v; end
  def mp=(v); @mp = v; end
  def change_level(v, _show); @level = v; end
  def change_exp(v, _show); @exp = v; end
  def maxhp=(v); @maxhp = v; end
  def maxmp=(v); @maxmp = v; end
  def atk=(v); @atk = v; end
  def def=(v); @def = v; end
  def spi=(v); @spi = v; end
  def agi=(v); @agi = v; end
  def skill_learn?(skill); raise "VX expects skill obj" unless skill.respond_to?(:id); @skills.include?(skill.id); end
  def learn_skill(id); @skills << id unless @skills.include?(id); end
  def forget_skill(id); @skills.delete(id); end
  def state?(id); @states.include?(id); end
  def add_state(id); @states << id unless @states.include?(id); end
  def remove_state(id); @states.delete(id); end
  def class_id=(cid); @class_id = cid; end
end

class VxParty
  attr_reader :gold
  def initialize(ids); @actors = ids; @gold = 300; @counts = {}; end
  def gain_gold(n); @gold += n; end
  def members; @actors.map { |i| $game_actors[i] }; end
  def item_number(item); @counts[[item.class, item.id]] || 0; end
  def gain_item(item, delta, _inc = false); @counts[[item.class, item.id]] = item_number(item) + delta; end
  def add_actor(id); @actors << id if @actors.size < 4 && !@actors.include?(id); end
  def remove_actor(id); @actors.delete(id); end
end

$data_actors = [nil, FakeData.new(1, "Ralph"), FakeData.new(2, "Ulrika"), FakeData.new(3, "Bennett"), FakeData.new(4, "Ylva"), FakeData.new(5, "Extra")]
$game_actors = [nil, VxActor.new(1, "Ralph"), VxActor.new(2, "Ulrika"), VxActor.new(3, "Bennett"), VxActor.new(4, "Ylva"), VxActor.new(5, "Extra")]
$game_party = VxParty.new([1, 2, 3, 4])
$game_variables = FakeVariables.new
$game_switches = FakeSwitches.new
$game_self_switches = FakeSelfSwitches.new
$game_player = FakePlayer.new
$fake_files["Data/MapInfos.rvdata"] = { 1 => FakeMapInfo.new("Castle"), 2 => FakeMapInfo.new("Dungeon") }
$fake_files["Data/Map002.rvdata"] = FakeMap.new({
  3 => FakeEvent.new(3, "Lever", 6, 7, [FakePage.new(FakeCond.new(true, "B"), FakeGraphic.new(0, ""), [FakeCmd.new(405, ["Scrolling text!"])])])
})
$game_map = FakeGameMap.new(1, FakeMap.new({}))

res = call_editor(2, "EDITOR_SET", { "category" => "actors:1", "id" => "1:spi", "value" => 77 })
assert_eq(res["body"]["entry"]["value"], 77)
res = call_editor(2, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mp", "value" => 40 })
assert_eq(res["body"]["entry"]["value"], 40)
res = call_editor(2, "EDITOR_SET", { "category" => "skills:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
res = call_editor(2, "EDITOR_SET", { "category" => "classes:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
# VX max 4 members: adding 5th member fails closed with UNAVAILABLE
full_err = call_editor(2, "EDITOR_SET", { "category" => "party", "id" => "5", "value" => 5 })
assert_eq(full_err["type"], "ERROR")
assert_eq(full_err["body"]["code"], "RPG_GAME_EDITOR_UNAVAILABLE")
# VX swap order via @actors ID array
swp = call_editor(2, "EDITOR_SET", { "category" => "party", "id" => "2", "value" => 1 })
assert_eq(swp["body"]["entry"]["value"], 1)
assert_eq($game_party.members.map(&:id), [2, 1, 3, 4])
evs_vx = call_editor(2, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 2, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(evs_vx["body"]["events"][0]["pageUses"][0]["summary"], "首句：Scrolling text!")

# --- RGSS 3 (VX Ace) ---
class VxAceActor
  attr_reader :id, :name, :hp, :mp, :tp, :level, :exp, :class_id
  def initialize(id, name)
    @id = id; @name = name; @class_id = 1
    @hp = 80; @mp = 30; @tp = 15; @level = 5; @exp = 500
    @base_params = [120, 60, 20, 18, 16, 14, 12, 10]
    @param_plus = [0, 0, 0, 0, 0, 0, 0, 0]
    @skills = []; @states = []
  end
  def mhp; param(0); end
  def mmp; param(1); end
  def max_tp; 100; end
  def max_level; 99; end
  def param_base(i); @base_params[i]; end
  def param_plus(i); @param_plus[i]; end
  def param_rate(_i); 1.0; end
  def param_buff_rate(_i); 1.0; end
  def param_min(i); i == 1 ? 0 : 1; end
  def param_max(_i); 9999; end
  def param(i)
    value = param_base(i) + param_plus(i)
    value *= param_rate(i) * param_buff_rate(i)
    [[value, param_max(i)].min, param_min(i)].max.to_i
  end
  def add_param(i, d); @param_plus[i] += d; end
  def hp=(v); @hp = v; end
  def mp=(v); @mp = v; end
  def tp=(v); @tp = v; end
  def change_level(v, _show); @level = v; end
  def change_exp(v, _show); @exp = v; end
  def skill_learn?(skill); raise "VX/Ace expects skill obj" unless skill.respond_to?(:id); @skills.include?(skill.id); end
  def learn_skill(id); @skills << id unless @skills.include?(id); end
  def forget_skill(id); @skills.delete(id); end
  def death_state_id; 1; end
  def state?(id); @states.include?(id); end
  def add_state(id); @states << id unless @states.include?(id); end
  def remove_state(id); @states.delete(id); end
  def change_class(cid, keep_exp); raise "keep_exp must be true" unless keep_exp; @class_id = cid; end
end

class VxAceParty
  attr_reader :gold
  def initialize(ids); @actors = ids; @gold = 200; @counts = {}; end
  def max_gold; 99_999_999; end
  def gain_gold(n); @gold += n; end
  def all_members; @actors.map { |i| $game_actors[i] }; end
  def members; all_members; end
  def item_number(item); @counts[[item.class, item.id]] || 0; end
  def max_item_number(_item); 99; end
  def gain_item(item, delta, _inc = false); @counts[[item.class, item.id]] = item_number(item) + delta; end
  def add_actor(id); @actors << id unless @actors.include?(id); end
  def remove_actor(id); @actors.delete(id); end
  def swap_order(a, b); @actors[a], @actors[b] = @actors[b], @actors[a]; end
end

$game_actors = [nil, VxAceActor.new(1, "Eric"), VxAceActor.new(2, "Natalie")]
$game_party = VxAceParty.new([1, 2])
$game_variables = FakeVariables.new # New object triggers session path reset!
$data_mapinfos = { 1 => FakeMapInfo.new("Town") }
ace_map = FakeMap.new({
  1 => FakeEvent.new(1, "NPC", 3, 4, [FakePage.new(FakeCond.new(true, "C"), FakeGraphic.new(0, ""), [
    FakeCmd.new(101, ["Actor1", 0, 0, 2]),
    FakeCmd.new(401, ["Hello from VX Ace!"])
  ])])
})
$game_map = FakeGameMap.new(1, ace_map)

# Stale path from previous session is rejected!
stale = call_editor(3, "EDITOR_SET", { "category" => "variables:3", "id" => score_row["id"], "value" => 1 })
assert_eq(stale["type"], "ERROR")

# VXAce params, tp, skills (takes object), change_class, self-switch ignores code 101 face name
res = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:atk", "value" => 99 })
assert_eq(res["body"]["entry"]["value"], 99)
res = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:tp", "value" => 75 })
assert_eq(res["body"]["entry"]["value"], 75)
res = call_editor(3, "EDITOR_SET", { "category" => "skills:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
res = call_editor(3, "EDITOR_SET", { "category" => "classes:1", "id" => "1:2", "value" => true })
assert_eq(res["body"]["entry"]["value"], true)
res = call_editor(3, "EDITOR_SET", { "category" => "items", "id" => "2", "value" => 12 })
assert_eq(res["body"]["entry"]["value"], 12)
evs_ace = call_editor(3, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(evs_ace["body"]["events"][0]["pageUses"][0]["summary"], "首句：Hello from VX Ace!")

# Byte-bounded pagination
$data_system = FakeSystem.new([""] + (1..40).map { |i| "Var #{i}" }, [""])
(1..40).each { |i| $game_variables[i] = "\0" * 500 }
bounded = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(bounded["type"], "EDITOR_ENTRIES_RESULT")
raise "expected byte-bounded pagination" unless bounded["body"]["nextOffset"] && bounded["body"]["nextOffset"] < 40

puts "OK"
'''
        result = subprocess.run(
            ["ruby", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("OK", result.stdout)

    def test_ruby_script_attaches_to_top_level_object_from_singleton_scope(self) -> None:
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
src = File.binread(ARGV[0])
holder = Object.new
holder.singleton_class.class_eval do
  eval(src)
end
raise "expected top-level ::MkxpRuntimeEditor" unless Object.const_defined?(:MkxpRuntimeEditor)
raw = Object.const_get(:MkxpRuntimeEditor).dispatch('{"type":"EDITOR_CATEGORIES","body":{}}', 3)
raise "unexpected reply: #{raw}" unless raw.include?('"EDITOR_CATEGORIES_RESULT"')
puts "SINGLETON_OK"
'''
        result = subprocess.run(
            ["ruby", "-w", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("SINGLETON_OK", result.stdout)
        self.assertNotIn("already initialized constant", result.stderr)

    def test_ruby_editor_regressions_for_float_tp_utf16_encoding_frozen_and_title(self) -> None:
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
require "json"
load ARGV[0]

def assert_eq(actual, expected, msg = "")
  raise "ASSERT_EQ FAILED #{msg}: expected #{expected.inspect}, got #{actual.inspect}" unless actual == expected
end

def call_editor(ver, type, body = {})
  JSON.parse(MkxpRuntimeEditor.dispatch(JSON.generate({ "type" => type, "body" => body }), ver))
end

FakeSystem = Struct.new(:variables, :switches)
FakeItem = Struct.new(:id, :name)
class FakeVars; def initialize; @d = []; end; def [](i); @d[i].nil? ? 0 : @d[i]; end; def []=(i, v); @d[i] = v; end; end
class FakeSw; def initialize; @d = []; end; def [](i); @d[i] || false; end; def []=(i, v); @d[i] = v; end; end
class FakeMap; attr_accessor :need_refresh; def initialize(id); @id = id; end; def map_id; @id; end; end

class FloatTpActor
  attr_reader :id, :name, :hp, :mp, :tp, :level, :exp, :class_id
  def initialize
    @id = 1; @name = "😀" * 100
    @hp = 50; @mp = 20; @tp = 17.85; @level = 1; @exp = 1_500_000_000; @class_id = 1
  end
  def mhp; 100; end; def mmp; 50; end; def max_tp; 100; end; def max_level; 99; end
  def hp=(v); @hp = v; end; def mp=(v); @mp = v; end; def tp=(v); @tp = v; end
  def change_level(v, _); @level = v; end; def change_exp(v, _); @exp = v; end
  def param(i); i == 2 ? 1500 : 10; end
  def add_param(i, d); end
  def param_min(i); i == 1 ? 0 : 1; end
  def param_max(_i); 999; end
  def change_class(cid); @class_id = cid; end # 1-arg custom script arity
end

class TwoArgGainParty
  attr_reader :gold
  def initialize(actors); @actors = actors; @gold = 100; @counts = {}; end
  def members; @actors; end
  def all_members; @actors; end
  def max_gold; 99_999_999; end
  def gain_gold(n); @gold += n; end
  def item_number(item); @counts[item.id] || 0; end
  def gain_item(item, delta = 1); @counts[item.id] = item_number(item) + delta; end # arity == -2
end

$data_system = FakeSystem.new(["", "AsciiVar", "EmojiVar", "FrozenOuter", "BadKeys", "SjisVar"], ["", "S1"])
$data_items = [nil, FakeItem.new(1, "Herb"), FakeItem.new(99, "MismatchedId")]
$data_classes = [nil, FakeItem.new(1, "Hero"), FakeItem.new(2, "Sage")]
$game_variables = FakeVars.new
$game_switches = FakeSw.new
$game_map = FakeMap.new(1)
$game_party = TwoArgGainParty.new([FloatTpActor.new])

# 1. Float TP (from standard VX Ace init_tp -> rand * 25) is readable & editable as integer, and limit-broken stats expand upper bound
actor_rows = call_editor(3, "EDITOR_ENTRIES", { "category" => "actors:1", "query" => "", "offset" => 0, "limit" => 40 })
tp_row = actor_rows["body"]["entries"].find { |e| e["id"] == "1:tp" }
assert_eq(tp_row["valueType"], "number", "float tp must be number")
assert_eq(tp_row["value"], 17, "float tp truncated to int")
tp_set = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:tp", "value" => 60 })
assert_eq(tp_set["body"]["entry"]["value"], 60, "tp updated")
exp_row = actor_rows["body"]["entries"].find { |e| e["id"] == "1:exp" }
assert_eq(exp_row["max"], 1_500_000_000, "existing limit-broken stat expands upper bound")
atk_row = actor_rows["body"]["entries"].find { |e| e["id"] == "1:atk" }
assert_eq(atk_row["valueType"], "unsupported", "unverifiable custom VX Ace param is read-only")

# 2. UTF-16 code unit alignment on labels and text variables (supplementary plane emoji)
$game_variables[2] = "😀" * 300 # 300 chars but 600 UTF-16 code units (> 500)
emoji_res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "EmojiVar", "offset" => 0, "limit" => 40 })
assert_eq(emoji_res["body"]["entries"][0]["valueType"], "unsupported", "600 UTF-16 units must be unsupported")
$game_variables[2] = "😀" * 250 # 500 UTF-16 code units (exact boundary)
emoji_ok = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "EmojiVar", "offset" => 0, "limit" => 40 })
assert_eq(emoji_ok["body"]["entries"][0]["valueType"], "text", "500 UTF-16 units must be text")
cats = call_editor(3, "EDITOR_CATEGORIES")
actor_lbl = cats["body"]["categories"].find { |c| c["id"] == "actors" }["groups"][0]["label"]
assert_eq(actor_lbl.encode("UTF-16LE").bytesize / 2, 160, "emoji label truncated to 160 UTF-16 units")

# 3. RGSS1/2 ASCII-8BIT and Shift_JIS string variable writeback preserves encoding
$game_variables[1] = "勇者".dup.force_encoding(Encoding::ASCII_8BIT)
call_editor(1, "EDITOR_SET", { "category" => "variables", "id" => "1", "value" => "魔王" })
assert_eq($game_variables[1].encoding, Encoding::ASCII_8BIT, "preserves ASCII-8BIT encoding")
assert_eq(("名前:".dup.force_encoding(Encoding::ASCII_8BIT) + $game_variables[1]).bytesize, 13, "ASCII-8BIT concat safe")

$game_variables[5] = "勇者".encode(Encoding::Windows_31J)
call_editor(1, "EDITOR_SET", { "category" => "variables", "id" => "5", "value" => "魔王" })
assert_eq($game_variables[5].encoding, Encoding::Windows_31J, "preserves Windows_31J encoding")
bad_enc = call_editor(1, "EDITOR_SET", { "category" => "variables", "id" => "5", "value" => "😀" })
assert_eq(bad_enc["type"], "ERROR", "rejects unrepresentable char for target encoding")
assert_eq(bad_enc["body"]["code"], "RPG_GAME_EDITOR_INVALID")

# 4. Frozen outer container propagates read-only status to unfrozen nested descendants
$game_variables[3] = { "inner" => [10, 20] }.freeze
outer_entries = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:3", "query" => "", "offset" => 0, "limit" => 40 })
inner_cat = outer_entries["body"]["entries"][0]["children"]
inner_entries = call_editor(3, "EDITOR_ENTRIES", { "category" => inner_cat, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(inner_entries["body"]["entries"][0]["valueType"], "unsupported", "frozen ancestor makes inner child unsupported")
inner_err = call_editor(3, "EDITOR_SET", { "category" => inner_cat, "id" => inner_entries["body"]["entries"][0]["id"], "value" => 99 })
assert_eq(inner_err["type"], "ERROR")

# 5. Unsupported / oversized hash keys remain visible as unsupported and are non-writable
$game_variables[4] = { 1.5 => 42, "a" * 600 => 77 }
bad_entries = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:4", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(bad_entries["body"]["entries"].length, 2, "all hash keys visible")
assert_eq(bad_entries["body"]["entries"].map { |e| e["valueType"] }, ["unsupported", "unsupported"])
bad_entries["body"]["entries"].each do |entry|
  w = call_editor(3, "EDITOR_SET", { "category" => "variables:4", "id" => entry["id"], "value" => 999 })
  assert_eq(w["type"], "ERROR", "unsupported hash key must reject set")
  assert_eq(w["body"]["code"], "RPG_GAME_EDITOR_INVALID")
end
assert_eq($game_variables[4][1.5], 42, "unsupported key untouched")

# 6. Custom arity (gain_item arity -2, change_class arity 1) and DB index integrity
items = call_editor(3, "EDITOR_ENTRIES", { "category" => "items", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(items["body"]["entries"].map { |e| e["id"] }, ["1"], "skips mismatched DB index/id")
item_set = call_editor(3, "EDITOR_SET", { "category" => "items", "id" => "1", "value" => 5 })
assert_eq(item_set["body"]["entry"]["value"], 5, "handles arity -2 gain_item")
cls_set = call_editor(3, "EDITOR_SET", { "category" => "classes:1", "id" => "1:2", "value" => true })
assert_eq(cls_set["body"]["entry"]["value"], true, "handles 1-arg change_class")

# 7. Returning to Scene_Title reports NOT_READY and empty groups even with stale $game_map.map_id > 0
class Scene_Title; end
module SceneManager
  def self.scene; @scene; end
  def self.scene=(s); @scene = s; end
end
SceneManager.scene = Scene_Title.new
title_err = call_editor(3, "EDITOR_ENTRIES", { "category" => "gold", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(title_err["type"], "ERROR", "SceneManager Scene_Title must be not ready")
assert_eq(title_err["body"]["code"], "RPG_GAME_EDITOR_NOT_READY")
title_cats = call_editor(3, "EDITOR_CATEGORIES")
assert_eq(title_cats["body"]["categories"].find { |c| c["id"] == "actors" }["groups"], [], "title screen has empty actor groups")
SceneManager.scene = Object.new
$scene = Scene_Title.new
xp_title_err = call_editor(1, "EDITOR_ENTRIES", { "category" => "gold", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(xp_title_err["type"], "ERROR", "$scene Scene_Title must be not ready")
assert_eq(xp_title_err["body"]["code"], "RPG_GAME_EDITOR_NOT_READY")

# 8. Custom zero carry limits (e.g. equipped unique items where max_item_number returns 0) are honored instead of falling back to 99
SceneManager.scene = Object.new
$scene = Object.new
class ZeroCapParty < TwoArgGainParty
  def max_gold; 0; end
  def max_item_number(_item); 0; end
end
$game_party = ZeroCapParty.new([FloatTpActor.new])
zero_gold = call_editor(3, "EDITOR_ENTRIES", { "category" => "gold", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(zero_gold["body"]["entries"][0]["max"], 0, "max_gold == 0 must not fall back")
zero_items = call_editor(3, "EDITOR_ENTRIES", { "category" => "items", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(zero_items["body"]["entries"][0]["max"], 0, "max_item_number == 0 must not fall back to 99")
zero_reject = call_editor(3, "EDITOR_SET", { "category" => "items", "id" => "1", "value" => 1 })
assert_eq(zero_reject["type"], "ERROR", "writing > 0 to 0-cap item must fail validation")
assert_eq(zero_reject["body"]["code"], "RPG_GAME_EDITOR_INVALID")

puts "REGRESSIONS_OK"
'''
        result = subprocess.run(
            ["ruby", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("REGRESSIONS_OK", result.stdout)

    def test_ruby_editor_custom_objects_and_hash_keys_are_readonly_and_safe(self) -> None:
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
require "json"
load ARGV[0]

def assert_eq(actual, expected, msg = "")
  raise "ASSERT_EQ FAILED #{msg}: expected #{expected.inspect}, got #{actual.inspect}" unless actual == expected
end

def call_editor(ver, type, body = {})
  JSON.parse(MkxpRuntimeEditor.dispatch(JSON.generate({ "type" => type, "body" => body }), ver))
end

FakeSystem = Struct.new(:variables, :switches)
class CountingVars
  attr_reader :set_calls
  def initialize
    @d = []
    @set_calls = 0
  end
  def reset_counts!
    @set_calls = 0
  end
  def [](i)
    nil.equal?(@d[i]) ? 0 : @d[i]
  end
  def []=(i, v)
    @set_calls += 1
    @d[i] = v
  end
  def raw_set(i, v)
    @d[i] = v
  end
end
class FakeSw; def initialize; @d = []; end; def [](i); @d[i] || false; end; def []=(i, v); @d[i] = v; end; end
class FakeMap; attr_accessor :need_refresh; def initialize(id); @id = id; end; def map_id; @id; end; end
class FakeParty; def members; []; end; def all_members; []; end; end

class GameString < String
  attr_reader :tag
  def initialize(str, tag)
    super(str)
    @tag = tag
  end
end

class EqTrap
  attr_reader :eq_calls
  def initialize(mode)
    @mode = mode
    @eq_calls = 0
  end
  def ==(_other)
    @eq_calls += 1
    raise "custom == must not be called" if @mode == :raise
    true
  end
end

class BadHashKey
  attr_reader :to_s_calls, :inspect_calls, :hash_calls, :eql_calls
  def initialize
    @armed = false
    @to_s_calls = 0
    @inspect_calls = 0
    @hash_calls = 0
    @eql_calls = 0
  end
  def arm!
    @armed = true
    @to_s_calls = 0
    @inspect_calls = 0
    @hash_calls = 0
    @eql_calls = 0
  end
  def to_s
    @to_s_calls += 1
    raise "BadHashKey#to_s exploded"
  end
  def inspect
    @inspect_calls += 1
    raise "BadHashKey#inspect exploded"
  end
  def hash
    @hash_calls += 1 if @armed
    12345
  end
  def eql?(other)
    @eql_calls += 1 if @armed
    equal?(other)
  end
end

$data_system = FakeSystem.new([
  "", "TopGS", "ArrGS", "HashGS", "SwapHash", "SwapTop",
  "EqRaise", "EqTrue", "CustomKeyHash", "PlainUtf8", "PlainSjis", "PlainBool", "PlainNum",
  "WsHash", "SwapKeyHash", "BasicObjVar", "LyingSubVar"
], [""])
$game_variables = CountingVars.new
$game_switches = FakeSw.new
$game_map = FakeMap.new(1)
$game_party = FakeParty.new

# 1. Top-level and nested GameString must be read-only and never overwritten
top_gs = GameString.new("hero_title", :top_state)
arr_gs = GameString.new("arr_secret", :arr_state)
hash_gs = GameString.new("hash_secret", :hash_state)
$game_variables.raw_set(1, top_gs)
$game_variables.raw_set(2, [arr_gs, "plain_arr"])
$game_variables.raw_set(3, { "gs" => hash_gs, "plain" => "plain_hash" })

top_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "TopGS", "offset" => 0, "limit" => 40 })
assert_eq(top_list["body"]["entries"][0]["valueType"], "unsupported", "top-level GameString must be unsupported")
assert_eq(top_list["body"]["entries"][0]["value"], nil, "top-level GameString value must be nil")

$game_variables.reset_counts!
top_err = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "1", "value" => "new_text" })
assert_eq(top_err["type"], "ERROR", "top-level GameString write must fail")
assert_eq(top_err["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "top-level GameString write must not call setter")
assert_eq($game_variables[1].equal?(top_gs), true, "top-level GameString identity preserved")
assert_eq($game_variables[1].class, GameString, "top-level GameString class preserved")
assert_eq($game_variables[1].tag, :top_state, "top-level GameString ivar preserved")

arr_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:2", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(arr_list["body"]["entries"][0]["valueType"], "unsupported", "nested array GameString must be unsupported")
assert_eq(arr_list["body"]["entries"][1]["valueType"], "text", "sibling plain string in array must be editable")
$game_variables.reset_counts!
arr_err = call_editor(3, "EDITOR_SET", { "category" => "variables:2", "id" => arr_list["body"]["entries"][0]["id"], "value" => "x" })
assert_eq(arr_err["type"], "ERROR")
assert_eq(arr_err["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "nested array GameString write must not call setter")
assert_eq($game_variables[2][0].equal?(arr_gs), true)
assert_eq($game_variables[2][0].tag, :arr_state)
arr_ok = call_editor(3, "EDITOR_SET", { "category" => "variables:2", "id" => arr_list["body"]["entries"][1]["id"], "value" => "edited_arr" })
assert_eq(arr_ok["body"]["entry"]["value"], "edited_arr")
assert_eq($game_variables[2][0].equal?(arr_gs), true, "editing sibling preserves GameString identity")
assert_eq($game_variables[2][0].tag, :arr_state)

hash_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:3", "query" => "", "offset" => 0, "limit" => 40 })
gs_row = hash_list["body"]["entries"].find { |e| e["label"] == "gs" }
plain_row = hash_list["body"]["entries"].find { |e| e["label"] == "plain" }
assert_eq(gs_row["valueType"], "unsupported", "nested hash GameString must be unsupported")
assert_eq(plain_row["valueType"], "text", "sibling plain string in hash must be editable")
$game_variables.reset_counts!
hash_err = call_editor(3, "EDITOR_SET", { "category" => "variables:3", "id" => gs_row["id"], "value" => "x" })
assert_eq(hash_err["type"], "ERROR")
assert_eq(hash_err["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "nested hash GameString write must not call setter")
assert_eq($game_variables[3]["gs"].equal?(hash_gs), true)
assert_eq($game_variables[3]["gs"].tag, :hash_state)
hash_ok = call_editor(3, "EDITOR_SET", { "category" => "variables:3", "id" => plain_row["id"], "value" => "edited_hash" })
assert_eq(hash_ok["body"]["entry"]["value"], "edited_hash")
assert_eq($game_variables[3]["gs"].equal?(hash_gs), true)

# 2. Listed as plain String, swapped to GameString by game before EDITOR_SET
$game_variables.raw_set(4, { "slot" => "plain_before" })
$game_variables.raw_set(5, "plain_top")
swap_hash_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:4", "query" => "", "offset" => 0, "limit" => 40 })
slot_row = swap_hash_list["body"]["entries"][0]
assert_eq(slot_row["valueType"], "text")
swapped_nested = GameString.new("plain_before", :swapped_nested)
swapped_top = GameString.new("plain_top", :swapped_top)
$game_variables.raw_set(4, { "slot" => swapped_nested })
$game_variables.raw_set(5, swapped_top)
$game_variables.reset_counts!
sw_err1 = call_editor(3, "EDITOR_SET", { "category" => "variables:4", "id" => slot_row["id"], "value" => "after" })
assert_eq(sw_err1["type"], "ERROR")
assert_eq(sw_err1["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "swapped nested GameString must not call setter")
assert_eq($game_variables[4]["slot"].equal?(swapped_nested), true)
assert_eq($game_variables[4]["slot"].tag, :swapped_nested)
sw_err2 = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "5", "value" => "after" })
assert_eq(sw_err2["type"], "ERROR")
assert_eq(sw_err2["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "swapped top GameString must not call setter")
assert_eq($game_variables[5].equal?(swapped_top), true)
assert_eq($game_variables[5].tag, :swapped_top)

# 3. Unknown objects with custom == must never have == invoked during boolean checks
eq_raise = EqTrap.new(:raise)
eq_true = EqTrap.new(:true)
$game_variables.raw_set(6, eq_raise)
$game_variables.raw_set(7, eq_true)
eq_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "Eq", "offset" => 0, "limit" => 40 })
assert_eq(eq_list["body"]["entries"].map { |e| e["valueType"] }, ["unsupported", "unsupported"], "EqTrap must be unsupported")
assert_eq(eq_raise.eq_calls, 0, "must not call == on unknown object (raise)")
assert_eq(eq_true.eq_calls, 0, "must not call == on unknown object (true)")
$game_variables.reset_counts!
eq_set = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "7", "value" => false })
assert_eq(eq_set["type"], "ERROR")
assert_eq(eq_set["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(eq_true.eq_calls, 0, "setter must not call == on unknown object")
assert_eq($game_variables.set_calls, 0)

# 4. Hash with custom key (whose to_s/inspect explode) + GameString key + ordinary keys
bad_key = BadHashKey.new
gs_key = GameString.new("gs_key", :key_state)
mixed_hash = { bad_key => "hidden", "alpha" => 10, gs_key => 20, :beta => true, 7 => "seven" }
bad_key.arm!
$game_variables.raw_set(8, mixed_hash)

# Paginate all entries with empty query (limit 2)
all_rows = []
offset = 0
loop do
  page = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:8", "query" => "", "offset" => offset, "limit" => 2 })
  assert_eq(page["type"], "EDITOR_ENTRIES_RESULT", "hash page at offset #{offset} must succeed")
  all_rows.concat(page["body"]["entries"])
  offset = page["body"]["nextOffset"]
  break if offset.nil?
end
assert_eq(all_rows.length, 5, "all 5 hash entries paginated cleanly")
assert_eq(all_rows[0]["valueType"], "unsupported", "custom key row must be unsupported")
assert_eq(all_rows[2]["valueType"], "unsupported", "GameString key row must be unsupported")
assert_eq(all_rows[1]["label"], "alpha")
assert_eq(all_rows[3]["label"], ":beta")
assert_eq(all_rows[4]["label"], "7")
assert_eq(bad_key.to_s_calls, 0, "bad_key.to_s must never be called")
assert_eq(bad_key.inspect_calls, 0, "bad_key.inspect must never be called")
assert_eq(bad_key.hash_calls, 0, "must not re-lookup bad_key in hash")
assert_eq(bad_key.eql_calls, 0, "must not re-lookup bad_key in hash")

# Reject write to unsupported custom key row
$game_variables.reset_counts!
bad_key_write = call_editor(3, "EDITOR_SET", { "category" => "variables:8", "id" => all_rows[0]["id"], "value" => "x" })
assert_eq(bad_key_write["type"], "ERROR")
assert_eq(bad_key_write["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0)

# Search ordinary key succeeds without touching bad_key formatting/hash methods
search_alpha = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:8", "query" => "alpha", "offset" => 0, "limit" => 40 })
assert_eq(search_alpha["body"]["entries"].length, 1)
assert_eq(search_alpha["body"]["entries"][0]["label"], "alpha")
assert_eq(bad_key.to_s_calls, 0, "search must not call bad_key.to_s")
assert_eq(bad_key.inspect_calls, 0, "search must not call bad_key.inspect")

# Edit ordinary key on same hash succeeds and preserves custom key entry
alpha_edit = call_editor(3, "EDITOR_SET", { "category" => "variables:8", "id" => search_alpha["body"]["entries"][0]["id"], "value" => 42 })
assert_eq(alpha_edit["body"]["entry"]["value"], 42)
assert_eq($game_variables[8]["alpha"], 42)
assert_eq($game_variables[8].keys.any? { |k| k.equal?(bad_key) }, true, "custom key preserved in hash")
assert_eq(bad_key.to_s_calls, 0)
assert_eq(bad_key.inspect_calls, 0)

# 5. Ordinary UTF-8, Windows_31J, boolean, and numeric variables remain editable
$game_variables.raw_set(9, "你好")
$game_variables.raw_set(10, "勇者".encode(Encoding::Windows_31J))
$game_variables.raw_set(11, true)
$game_variables.raw_set(12, 3.5)
r9 = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "9", "value" => "世界" })
assert_eq(r9["body"]["entry"]["value"], "世界")
assert_eq($game_variables[9].class, String)
r10 = call_editor(1, "EDITOR_SET", { "category" => "variables", "id" => "10", "value" => "魔王" })
assert_eq(r10["body"]["entry"]["value"], "魔王")
assert_eq($game_variables[10].encoding, Encoding::Windows_31J)
r11 = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "11", "value" => false })
assert_eq(r11["body"]["entry"]["value"], false)
r12 = call_editor(3, "EDITOR_SET", { "category" => "variables", "id" => "12", "value" => -12.25 })
assert_eq(r12["body"]["entry"]["value"], -12.25)

# 6. Whitespace-only plain String Hash keys are supported and must not be labeled as unsupported
$game_variables.raw_set(13, { "   " => 42, "" => 7, "\t" => "tab" })
ws_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:13", "query" => "", "offset" => 0, "limit" => 40 })
ws_entries = ws_list["body"]["entries"]
assert_eq(ws_entries.length, 3)
assert_eq(ws_entries[0]["label"], '"   "', "whitespace-only plain String key must not become unsupported label")
assert_eq(ws_entries[0]["valueType"], "number")
assert_eq(ws_entries[1]["label"], '""')
assert_eq(ws_entries[2]["label"], '"\t"')
ws_search_unsup = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:13", "query" => "不支持", "offset" => 0, "limit" => 40 })
assert_eq(ws_search_unsup["body"]["entries"].length, 0, "supported whitespace key must not match unsupported label search")
ws_edit = call_editor(3, "EDITOR_SET", { "category" => "variables:13", "id" => ws_entries[0]["id"], "value" => 99 })
assert_eq(ws_edit["body"]["entry"]["value"], 99)
assert_eq($game_variables[13]["   "], 99)

# 7. Swapping a plain String Hash key to a GameString key between list and write must reject the write
$game_variables.raw_set(14, { "foo" => "before" })
sk_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:14", "query" => "", "offset" => 0, "limit" => 40 })
foo_id = sk_list["body"]["entries"][0]["id"]
swapped_key = GameString.new("foo", :swapped_key_state)
$game_variables.raw_set(14, { swapped_key => "before" })
$game_variables.reset_counts!
sk_err = call_editor(3, "EDITOR_SET", { "category" => "variables:14", "id" => foo_id, "value" => "after" })
assert_eq(sk_err["type"], "ERROR", "swapped GameString Hash key must reject write")
assert_eq(sk_err["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq($game_variables.set_calls, 0, "swapped GameString Hash key must not call setter")
assert_eq($game_variables[14].keys.first.equal?(swapped_key), true)
assert_eq($game_variables[14][swapped_key], "before")

# 8. BasicObject and lying String/Array/Hash subclasses stay safely read-only
class BasicKeyTrap < BasicObject
  def hash; 99991; end
  def eql?(other); equal?(other); end
  def method_missing(m, *_a); ::Kernel.raise "BasicKeyTrap##{m} called"; end
end
class LyingString < String
  def instance_of?(_cls); true; end
  def to_s; raise "LyingString#to_s"; end
  def inspect; raise "LyingString#inspect"; end
end
class LyingArray < Array
  def instance_of?(_cls); true; end
  def frozen?; false; end
end
$game_variables.raw_set(15, { BasicKeyTrap.new => 1, "plain" => BasicKeyTrap.new })
$game_variables.raw_set(16, [LyingString.new("x"), LyingArray.new([1])])
b_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:15", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(b_list["body"]["entries"].map { |e| e["valueType"] }, ["unsupported", "unsupported"])
assert_eq(b_list["body"]["entries"][0]["label"], "不支持的键")
l_list = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:16", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(l_list["body"]["entries"].map { |e| e["valueType"] }, ["unsupported", "unsupported"])

puts "CUSTOM_OBJECTS_OK"
'''
        result = subprocess.run(
            ["ruby", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("CUSTOM_OBJECTS_OK", result.stdout)

    def test_ruby_editor_lazy_pagination_and_direct_writes(self) -> None:
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
require "json"
load ARGV[0]

def assert_eq(actual, expected, msg = "")
  raise "ASSERT_EQ FAILED #{msg}: expected #{expected.inspect}, got #{actual.inspect}" unless actual == expected
end

def assert_true(cond, msg = "")
  raise "ASSERT_TRUE FAILED #{msg}" unless cond
end

def call_editor(ver, type, body = {})
  JSON.parse(MkxpRuntimeEditor.dispatch(JSON.generate({ "type" => type, "body" => body }), ver))
end

# Instrument describe_variable, hash_key_info, and page_summary call counts without altering behavior
$describe_var_calls = 0
$hash_key_info_calls = 0
$page_summary_calls = 0
MkxpRuntimeEditor.singleton_class.class_eval do
  alias_method :__orig_describe_variable, :describe_variable
  def describe_variable(*args, **kwargs)
    $describe_var_calls += 1
    __orig_describe_variable(*args, **kwargs)
  end
  alias_method :__orig_hash_key_info, :hash_key_info
  def hash_key_info(key)
    $hash_key_info_calls += 1
    __orig_hash_key_info(key)
  end
  alias_method :__orig_page_summary, :page_summary
  def page_summary(page)
    $page_summary_calls += 1
    __orig_page_summary(page)
  end
end

def var_path_count
  MkxpRuntimeEditor.instance_variable_get(:@var_paths).size
end

FakeSystem = Struct.new(:variables, :switches)
FakeData = Struct.new(:id, :name)
FakeMapInfo = Struct.new(:name)
FakeCond = Struct.new(:self_switch_valid, :self_switch_ch)
FakeGraphic = Struct.new(:tile_id, :character_name)
FakeCmd = Struct.new(:code, :parameters)
FakeEvent = Struct.new(:id, :name, :x, :y, :pages)
FakeMap = Struct.new(:events)

class CountingPage
  attr_reader :condition, :graphic, :list_reads
  def initialize(condition, graphic, list)
    @condition = condition
    @graphic = graphic
    @list = list
    @list_reads = 0
  end
  def list
    @list_reads += 1
    @list
  end
  def reset_reads!; @list_reads = 0; end
end

class CountingSwitches
  attr_reader :reads
  def initialize; @d = []; @reads = 0; end
  def reset!; @reads = 0; end
  def [](i); @reads += 1; @d[i] || false; end
  def []=(i, v); @d[i] = v; end
end

class CountingVariables
  attr_reader :reads
  def initialize; @d = []; @reads = 0; end
  def reset!; @reads = 0; end
  def [](i); @reads += 1; @d[i].nil? ? 0 : @d[i]; end
  def []=(i, v); @d[i] = v; end
  def raw_set(i, v); @d[i] = v; end
end

class CountingSelfSwitches
  attr_reader :reads
  def initialize; @d = {}; @reads = 0; end
  def reset!; @reads = 0; end
  def [](k); @reads += 1; @d[k] == true; end
  def []=(k, v); @d[k] = v; end
end

class CountingActor
  attr_reader :id, :name, :skill_reads, :state_reads, :class_id
  def initialize(id, name)
    @id = id; @name = name; @class_id = 1
    @skills = {}; @states = {}
    @skill_reads = 0; @state_reads = 0
  end
  def reset!; @skill_reads = 0; @state_reads = 0; end
  def skill_learn?(skill); @skill_reads += 1; !!@skills[skill.id]; end
  def learn_skill(id); @skills[id] = true; end
  def forget_skill(id); @skills.delete(id); end
  def state?(id); @state_reads += 1; !!@states[id]; end
  def add_state(id); @states[id] = true; end
  def remove_state(id); @states.delete(id); end
  def death_state_id; 1; end
  def change_class(cid, _keep = true); @class_id = cid; end
end

class CountingParty
  attr_reader :gold, :item_reads, :item_max_reads
  def initialize(actors)
    @actors = actors; @gold = 100; @counts = {}
    @item_reads = 0; @item_max_reads = 0
  end
  def reset!; @item_reads = 0; @item_max_reads = 0; end
  def members; @actors; end
  def all_members; @actors; end
  def max_gold; 9999999; end
  def gain_gold(n); @gold += n; end
  def item_number(item); @item_reads += 1; @counts[item.id] || 0; end
  def max_item_number(_item); @item_max_reads += 1; 99; end
  def gain_item(item, delta, _inc = false); @counts[item.id] = (@counts[item.id] || 0) + delta; end
end

class FakeGameMap
  attr_accessor :need_refresh
  def initialize(map_id, map); @map_id = map_id; @map = map; @need_refresh = false; end
  def map_id; @map_id; end
end

# 1. 5,000 switches: reading 1 row must only read O(page) switches; editing 1 switch must not scan all 5,000
sw_names = [""] + (1..5000).map { |i| i <= 10 ? "NamedSw #{i}" : "" }
var_names = [""] + (1..5000).map { |i| i <= 5 ? "NamedVar #{i}" : "" }
$data_system = FakeSystem.new(var_names, sw_names)
$data_items = [nil] + (1..2000).map { |i| FakeData.new(i, i <= 5 ? "Item #{i}" : "") }
$data_weapons = [nil, FakeData.new(1, "Sword")]
$data_armors = [nil, FakeData.new(1, "Shield")]
$data_skills = [nil] + (1..1000).map { |i| FakeData.new(i, "Skill #{i}") }
$data_states = [nil] + (1..500).map { |i| FakeData.new(i, "State #{i}") }
$data_classes = [nil] + (1..200).map { |i| FakeData.new(i, "Class #{i}") }
$data_actors = [nil, FakeData.new(1, "Hero")]

actor1 = CountingActor.new(1, "Hero")
$game_actors = [nil, actor1]
$game_party = CountingParty.new([actor1])
$game_switches = CountingSwitches.new
$game_variables = CountingVariables.new
$game_self_switches = CountingSelfSwitches.new

ev_pages = {}
events_hash = {}
(1..200).each do |i|
  p = CountingPage.new(FakeCond.new(true, "A"), FakeGraphic.new(0, ""), [FakeCmd.new(401, ["Event #{i} text"])])
  ev_pages[i] = p
  events_hash[i] = FakeEvent.new(i, i == 150 ? "TargetGate" : "Door #{i}", i, 1, [p])
end
$data_mapinfos = { 1 => FakeMapInfo.new("Hall") }
$game_map = FakeGameMap.new(1, FakeMap.new(events_hash))

$game_switches.reset!
sw_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "switches", "query" => "", "offset" => 0, "limit" => 1 })
assert_eq(sw_p1["body"]["entries"].map { |e| e["id"] }, ["1"])
assert_eq(sw_p1["body"]["nextOffset"], 1)
assert_true($game_switches.reads <= 2, "5000 switches limit=1 should read <=2 switches, got #{$game_switches.reads}")

$game_switches.reset!
sw_mid = call_editor(3, "EDITOR_ENTRIES", { "category" => "switches", "query" => "", "offset" => 2500, "limit" => 1 })
assert_eq(sw_mid["body"]["entries"].length, 1)
assert_eq(sw_mid["body"]["nextOffset"], 2501)
assert_true($game_switches.reads <= 2, "5000 switches offset=2500 limit=1 should read <=2 switches, got #{$game_switches.reads}")

$game_switches.reset!
sw_set = call_editor(3, "EDITOR_SET", { "category" => "switches", "id" => "42", "value" => true })
assert_eq(sw_set["body"]["entry"]["value"], true)
assert_true($game_switches.reads <= 3, "set switch must read only target switch, got #{$game_switches.reads}")

# 2. 5,000 root variables + items + skills + states lazy reads & direct set
$game_variables.reset!
v_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "", "offset" => 0, "limit" => 1 })
assert_eq(v_p1["body"]["entries"].map { |e| e["id"] }, ["1"])
assert_true($game_variables.reads <= 2, "5000 vars limit=1 should read <=2 vars, got #{$game_variables.reads}")

$game_party.reset!
it_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "items", "query" => "", "offset" => 0, "limit" => 2 })
assert_eq(it_p1["body"]["entries"].length, 2)
assert_true($game_party.item_reads <= 3, "2000 items limit=2 should read <=3 item counts, got #{$game_party.item_reads}")
$game_party.reset!
it_set = call_editor(3, "EDITOR_SET", { "category" => "items", "id" => "777", "value" => 5 })
assert_eq(it_set["body"]["entry"]["value"], 5)
assert_true($game_party.item_reads <= 4, "set item should only read target item, got #{$game_party.item_reads}")

actor1.reset!
sk_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "skills:1", "query" => "", "offset" => 0, "limit" => 2 })
assert_eq(sk_p1["body"]["entries"].length, 2)
assert_true(actor1.skill_reads <= 3, "1000 skills limit=2 should read <=3 skills, got #{actor1.skill_reads}")
actor1.reset!
sk_set = call_editor(3, "EDITOR_SET", { "category" => "skills:1", "id" => "1:500", "value" => true })
assert_eq(sk_set["body"]["entry"]["value"], true)
assert_true(actor1.skill_reads <= 2, "set skill should only read target skill, got #{actor1.skill_reads}")

actor1.reset!
st_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "states:1", "query" => "", "offset" => 0, "limit" => 2 })
assert_eq(st_p1["body"]["entries"].length, 2)
assert_true(actor1.state_reads <= 3, "500 states limit=2 should read <=3 states, got #{actor1.state_reads}")
actor1.reset!
st_set = call_editor(3, "EDITOR_SET", { "category" => "states:1", "id" => "1:120", "value" => true })
assert_eq(st_set["body"]["entry"]["value"], true)
assert_true(actor1.state_reads <= 2, "set state should only read target state, got #{actor1.state_reads}")

# 3. 1,000,000-element Array: O(1) index access & allocation for offset=0 and offset=999_500
big_array = Array.new(1_000_000, 7)
big_array[0] = 111
big_array[999_500] = 222
big_array[999_999] = 333
$big_array_reads = 0
def big_array.[](idx, *rest)
  $big_array_reads += 1
  super
end
$game_variables.raw_set(1, big_array)

$describe_var_calls = 0
$big_array_reads = 0
GC.start
malloc_before = GC.stat(:malloc_increase_bytes)
t0 = Process.clock_gettime(Process::CLOCK_MONOTONIC)
a0 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:1", "query" => "", "offset" => 0, "limit" => 1 })
t1 = Process.clock_gettime(Process::CLOCK_MONOTONIC)
malloc_delta = GC.stat(:malloc_increase_bytes) - malloc_before
assert_eq(a0["body"]["entries"].length, 1)
assert_eq(a0["body"]["entries"][0]["label"], "[0]")
assert_eq(a0["body"]["entries"][0]["value"], 111)
assert_eq(a0["body"]["nextOffset"], 1)
assert_eq($describe_var_calls, 1, "1M array limit=1 must describe only 1 item")
assert_eq($big_array_reads, 1, "1M array limit=1 must read only 1 element, got #{$big_array_reads}")
assert_true(malloc_delta < 256 * 1024, "1M array limit=1 must not enumerate all indices (malloc=#{malloc_delta})")
assert_true((t1 - t0) < 0.05, "1M array limit=1 must be fast (elapsed=#{t1 - t0}s)")

$describe_var_calls = 0
$big_array_reads = 0
GC.start
malloc_before = GC.stat(:malloc_increase_bytes)
a_late = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:1", "query" => "", "offset" => 999_500, "limit" => 1 })
malloc_delta_late = GC.stat(:malloc_increase_bytes) - malloc_before
assert_eq(a_late["body"]["entries"][0]["label"], "[999500]")
assert_eq(a_late["body"]["entries"][0]["value"], 222)
assert_eq(a_late["body"]["nextOffset"], 999_501)
assert_eq($describe_var_calls, 1, "1M array late offset limit=1 must describe only 1 item")
assert_eq($big_array_reads, 1, "1M array late offset limit=1 must read only 1 element, got #{$big_array_reads}")
assert_true(malloc_delta_late < 256 * 1024, "1M array late offset must not enumerate all indices (malloc=#{malloc_delta_late})")

a_last = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:1", "query" => "", "offset" => 999_999, "limit" => 1 })
assert_eq(a_last["body"]["entries"][0]["value"], 333)
assert_eq(a_last["body"]["nextOffset"], nil, "exact last page of 1M array has nextOffset=nil")

a_past = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:1", "query" => "", "offset" => 1_000_000, "limit" => 1 })
assert_eq(a_past["body"]["entries"], [])
assert_eq(a_past["body"]["nextOffset"], nil)

# 4. Self-switch events: listing only summarizes current page; setting Event A never summarizes Event B
ev_pages.each_value(&:reset_reads!)
$page_summary_calls = 0
$game_self_switches.reset!
ev_p1 = call_editor(3, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "", "offset" => 0, "limit" => 2 })
assert_eq(ev_p1["body"]["events"].map { |e| e["id"] }, [1, 2])
assert_eq(ev_p1["body"]["nextOffset"], 2)
assert_eq($page_summary_calls, 2, "list events limit=2 must only summarize 2 events, got #{$page_summary_calls}")
assert_eq(ev_pages[3].list_reads, 0, "event 3 must not be summarized on page 1")
assert_eq($game_self_switches.reads, 8, "list events limit=2 must only read 8 self switches, got #{$game_self_switches.reads}")

ev_pages.each_value(&:reset_reads!)
$page_summary_calls = 0
ev_search = call_editor(3, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "targetgate", "offset" => 0, "limit" => 40 })
assert_eq(ev_search["body"]["events"].map { |e| e["id"] }, [150])
assert_eq(ev_search["body"]["nextOffset"], nil)
assert_eq($page_summary_calls, 1, "search event must only summarize matched event")
assert_eq(ev_pages[1].list_reads, 0, "non-matching event 1 must not be summarized")

ev_pages.each_value(&:reset_reads!)
$page_summary_calls = 0
ev_set = call_editor(3, "EDITOR_SELF_SWITCH_SET", { "mapId" => 1, "eventId" => 1, "key" => "A", "value" => true })
assert_eq(ev_set["body"]["event"]["switches"]["A"], true)
assert_eq(ev_pages[2].list_reads, 0, "writing event 1 must summarize event 2 ZERO times")
assert_eq(ev_pages[150].list_reads, 0, "writing event 1 must summarize event 150 ZERO times")
assert_true($page_summary_calls <= 1, "writing event 1 must summarize event 1 at most once, got #{$page_summary_calls}")

# 5. Pagination invariants: empty, named/unnamed boundary, live updates across pages, search+paginate, multibyte byte budget + var_path registration
MkxpRuntimeEditor.reset_state!
$data_system = FakeSystem.new(
  [""] + (1..12).map { |i| [2, 5, 9].include?(i) ? "KeyVar #{i}" : "" },
  [""] + (1..10).map { |i| [3, 7].include?(i) ? "KeySw #{i}" : "" }
)
$game_variables = CountingVariables.new
$game_switches = CountingSwitches.new
(1..12).each { |i| $game_variables.raw_set(i, i * 10) }

# Cross named ([2, 5, 9]) -> unnamed ([1, 3, 4, 6, 7, 8, 10, 11, 12]) with limit=4, updating live value before page 2
collected_ids = []
off = 0
page_num = 0
loop do
  page_num += 1
  $game_variables.raw_set(4, 9999) if page_num == 2 # live mutation before page 2!
  res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "", "offset" => off, "limit" => 4 })
  entries = res["body"]["entries"]
  if page_num == 2
    v4 = entries.find { |e| e["id"] == "4" }
    assert_eq(v4["value"], 9999, "next page must see live updated value")
  end
  collected_ids.concat(entries.map { |e| e["id"] })
  off = res["body"]["nextOffset"]
  break if off.nil?
end
assert_eq(collected_ids, %w[2 5 9 1 3 4 6 7 8 10 11 12], "named->unnamed pagination complete with no duplicates or gaps")

# Empty search result
empty_res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "does_not_exist", "offset" => 0, "limit" => 40 })
assert_eq(empty_res["body"]["entries"], [])
assert_eq(empty_res["body"]["nextOffset"], nil)

# Search + paginate across multiple pages ("变量" matches all 9 unnamed variables)
search_ids = []
off = 0
loop do
  res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables", "query" => "变量", "offset" => off, "limit" => 4 })
  search_ids.concat(res["body"]["entries"].map { |e| e["id"] })
  off = res["body"]["nextOffset"]
  break if off.nil?
end
assert_eq(search_ids, %w[1 3 4 6 7 8 10 11 12], "search pagination covers all matches without duplicates or gaps")

# Multi-byte UTF-8 text (500 3-byte chars = 1500 bytes/entry -> 40 entries > 48 KiB) in Hash + Array
# Verify byte-budget truncation AND that var paths are registered ONLY for delivered rows!
big_text = "汉" * 500
mb_hash = {}
(1..40).each { |i| mb_hash["k#{i}"] = big_text }
$game_variables.raw_set(2, mb_hash)
paths_before = var_path_count
$describe_var_calls = 0
h_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:2", "query" => "", "offset" => 0, "limit" => 40 })
p1_len = h_p1["body"]["entries"].length
assert_true(p1_len > 0 && p1_len < 40, "multibyte hash must truncate by 48 KiB byte budget (got #{p1_len})")
assert_eq(h_p1["body"]["nextOffset"], p1_len, "byte-truncated nextOffset must equal delivered count")
assert_eq(var_path_count - paths_before, p1_len, "var paths must be registered ONLY for delivered rows (expected #{p1_len}, got #{var_path_count - paths_before})")

# Finish paginating mb_hash and verify full concatenation without duplicates or omissions
seen_keys = h_p1["body"]["entries"].map { |e| e["label"] }
off = h_p1["body"]["nextOffset"]
loop do
  res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:2", "query" => "", "offset" => off, "limit" => 40 })
  seen_keys.concat(res["body"]["entries"].map { |e| e["label"] })
  off = res["body"]["nextOffset"]
  break if off.nil?
end
assert_eq(seen_keys, (1..40).map { |i| "k#{i}" }, "byte-truncated hash pagination complete with no duplicates or omissions")

# Same byte-budget var_path check on Array
mb_arr = Array.new(40, big_text)
$game_variables.raw_set(5, mb_arr)
paths_before = var_path_count
arr_p1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:5", "query" => "", "offset" => 0, "limit" => 40 })
arr_p1_len = arr_p1["body"]["entries"].length
assert_true(arr_p1_len > 0 && arr_p1_len < 40, "multibyte array must truncate by 48 KiB byte budget")
assert_eq(var_path_count - paths_before, arr_p1_len, "array var paths must be registered ONLY for delivered rows")
seen_arr = arr_p1["body"]["entries"].map { |e| e["label"] }
off = arr_p1["body"]["nextOffset"]
loop do
  res = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:5", "query" => "", "offset" => off, "limit" => 40 })
  seen_arr.concat(res["body"]["entries"].map { |e| e["label"] })
  off = res["body"]["nextOffset"]
  break if off.nil?
end
assert_eq(seen_arr, (0...40).map { |i| "[#{i}]" }, "byte-truncated array pagination complete with no duplicates or omissions")

# Hash with 2,000 entries: requesting offset=50, limit=3 only describes & classifies 3 keys/values (not 2,000 or 54)
big_hash = {}
(1..2000).each { |i| big_hash["h#{i}"] = i }
$game_variables.raw_set(9, big_hash)
$describe_var_calls = 0
$hash_key_info_calls = 0
paths_before = var_path_count
bh_page = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:9", "query" => "", "offset" => 50, "limit" => 3 })
assert_eq(bh_page["body"]["entries"].map { |e| e["label"] }, %w[h51 h52 h53])
assert_eq(bh_page["body"]["nextOffset"], 53)
assert_eq($describe_var_calls, 3, "2000-entry hash limit=3 must describe only 3 items, got #{$describe_var_calls}")
assert_eq($hash_key_info_calls, 3, "unfiltered hash must classify only delivered keys, got #{$hash_key_info_calls}")
assert_eq(var_path_count - paths_before, 3, "2000-entry hash limit=3 must register only 3 paths")

# Maps with 1,000 entries: unfiltered offset=500, limit=1 reads only currentMapName + target map name
class CountingMapInfo
  attr_reader :name_reads
  def initialize(n); @n = n; @name_reads = 0; end
  def name; @name_reads += 1; @n; end
end
old_mapinfos = $data_mapinfos
$data_mapinfos = {}
(1..1000).each { |i| $data_mapinfos[i] = CountingMapInfo.new("Map #{i}") }
m_page = call_editor(3, "EDITOR_SELF_SWITCH_MAPS", { "query" => "", "offset" => 500, "limit" => 1 })
assert_eq(m_page["body"]["maps"].map { |m| m["id"] }, [501])
assert_eq(m_page["body"]["nextOffset"], 501)
assert_eq($data_mapinfos.values.sum(&:name_reads), 2, "unfiltered map pagination must read only currentMapName + target map")
$data_mapinfos = old_mapinfos

# Array search + pagination (matches indices containing "5" in 0...30 -> [5, 15, 25])
$game_variables.raw_set(10, (0...30).to_a)
$describe_var_calls = 0
arr_s1 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:10", "query" => "5", "offset" => 0, "limit" => 2 })
assert_eq(arr_s1["body"]["entries"].map { |e| e["label"] }, ["[5]", "[15]"])
assert_eq(arr_s1["body"]["nextOffset"], 2)
assert_eq($describe_var_calls, 2, "array search limit=2 must describe only 2 items")
arr_s2 = call_editor(3, "EDITOR_ENTRIES", { "category" => "variables:10", "query" => "5", "offset" => 2, "limit" => 2 })
assert_eq(arr_s2["body"]["entries"].map { |e| e["label"] }, ["[25]"])
assert_eq(arr_s2["body"]["nextOffset"], nil)

# Single event row exceeding 48 KiB still returns as first row ("首行处理") and advances nextOffset by 1
huge_pages = (1..200).map do
  CountingPage.new(FakeCond.new(true, "A"), FakeGraphic.new(0, ""), [FakeCmd.new(401, ["汉" * 100])])
end
$game_map = FakeGameMap.new(1, FakeMap.new({
  1 => FakeEvent.new(1, "HugeEv1", 1, 1, huge_pages),
  2 => FakeEvent.new(2, "SmallEv2", 2, 2, [CountingPage.new(FakeCond.new(true, "A"), FakeGraphic.new(0, ""), [FakeCmd.new(401, ["ok"])])])
}))
ev_huge1 = call_editor(3, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(ev_huge1["body"]["events"].map { |e| e["id"] }, [1], "oversized first row must still be delivered")
assert_eq(ev_huge1["body"]["nextOffset"], 1, "oversized first row advances nextOffset by 1")
ev_huge2 = call_editor(3, "EDITOR_SELF_SWITCH_EVENTS", { "mapId" => 1, "query" => "", "offset" => 1, "limit" => 40 })
assert_eq(ev_huge2["body"]["events"].map { |e| e["id"] }, [2])
assert_eq(ev_huge2["body"]["nextOffset"], nil)

puts "LAZY_PAGINATION_OK"
'''
        result = subprocess.run(
            ["ruby", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("LAZY_PAGINATION_OK", result.stdout)

    def test_ruby_editor_vx_ace_param_formula_and_edge_cases(self) -> None:
        script_path = RECIPE / "game-editor.rb"
        harness = r'''
require "json"
load ARGV[0]

def assert_eq(actual, expected, msg = "")
  raise "ASSERT_EQ FAILED #{msg}: expected #{expected.inspect}, got #{actual.inspect}" unless actual == expected
end

def call_editor(ver, type, body = {})
  JSON.parse(MkxpRuntimeEditor.dispatch(JSON.generate({ "type" => type, "body" => body }), ver))
end

FakeSystem = Struct.new(:variables, :switches)
class FakeVars; def initialize; @d = []; end; def [](i); @d[i].nil? ? 0 : @d[i]; end; def []=(i, v); @d[i] = v; end; end
class FakeSw; def initialize; @d = []; end; def [](i); @d[i] || false; end; def []=(i, v); @d[i] = v; end; end
class FakeMap; attr_accessor :need_refresh; def initialize(id); @id = id; end; def map_id; @id; end; end

class Rgss3FormulaActor
  attr_reader :id, :name, :hp, :mp, :tp, :level, :exp, :class_id
  attr_reader :add_param_calls, :refresh_calls, :hp_calls, :mp_calls, :tp_calls, :level_calls, :exp_calls

  def initialize(id, name, base:, equip:, plus:, rates:, buffs:)
    @id = id; @name = name; @class_id = 1
    @base = base.dup
    @equip = equip.dup
    @perm_plus = plus.dup
    @rates = rates.dup
    @buffs = buffs.dup
    @hp = 100; @mp = 40; @tp = 10; @level = 5; @exp = 200
    reset_counts!
  end

  def reset_counts!
    @add_param_calls = 0
    @refresh_calls = 0
    @hp_calls = 0; @mp_calls = 0; @tp_calls = 0; @level_calls = 0; @exp_calls = 0
  end

  def perm_plus(i); @perm_plus[i]; end
  def set_rate(i, r); @rates[i] = r; end
  def set_buff(i, b); @buffs[i] = b; end

  def param_base(i); @base[i]; end
  def param_plus(i); @perm_plus[i] + @equip[i]; end
  def param_rate(i); @rates[i]; end
  def param_buff_rate(i); @buffs[i] * 0.25 + 1.0; end
  def param_min(i); i == 1 ? 0 : 1; end
  def param_max(i); (i == 0 || i == 1) ? 9999 : 999; end
  def param(i)
    value = param_base(i) + param_plus(i)
    value *= param_rate(i) * param_buff_rate(i)
    [[value, param_max(i)].min, param_min(i)].max.to_i
  end

  def mhp; param(0); end
  def mmp; param(1); end
  def max_tp; 100; end
  def max_level; 99; end

  def refresh
    @refresh_calls += 1
    @hp = [[@hp, mhp].min, 0].max
    @mp = [[@mp, mmp].min, 0].max
  end

  def add_param(i, d)
    @add_param_calls += 1
    @perm_plus[i] += d
    refresh
  end

  def hp=(v); @hp_calls += 1; @hp = v; end
  def mp=(v); @mp_calls += 1; @mp = v; end
  def tp=(v); @tp_calls += 1; @tp = v; end
  def change_level(v, _show); @level_calls += 1; @level = v; end
  def change_exp(v, _show); @exp_calls += 1; @exp = v; end
end

class CustomFormulaActor < Rgss3FormulaActor
  # Non-standard script adds flat +50 AFTER multiplication, breaking standard RGSS3 inversion
  def param(i)
    super + 50
  end
end

class FakeParty
  def initialize(actors); @actors = actors; end
  def members; @actors; end
  def all_members; @actors; end
end

# Actor 1:
# pid 0 (mhp): base=400, equip=100, plus=0, rate=1.0, buff=0 -> 500
# pid 1 (mmp): base=50,  equip=10,  plus=0, rate=1.0, buff=0 -> 60
# pid 2 (atk): base=35,  equip=15,  plus=0, rate=2.0, buff=0 -> 50 * 2.0 = 100
# pid 3 (def): base=100, equip=50,  plus=550, rate=2.0, buff=0 -> 700 * 2.0 = 1400 -> clamped 999
# pid 4 (mat): base=40,  equip=10,  plus=0, rate=1.0, buff=0 -> 50
# pid 5 (mdf): base=40,  equip=10,  plus=0, rate=0.5, buff=0 -> 50 * 0.5 = 25
# pid 6 (agi): base=10,  equip=0,   plus=0, rate=1.15, buff=0 -> 10 * 1.15 = 11.5 -> 11
# pid 7 (luk): base=20,  equip=0,   plus=0, rate=1.2, buff=1 -> 20 * (1.2 * 1.25) = 30
actor = Rgss3FormulaActor.new(
  1, "Eric",
  base:  [400, 50, 35, 100, 40, 40, 10, 20],
  equip: [100, 10, 15,  50, 10, 10,  0,  0],
  plus:  [  0,  0,  0, 550,  0,  0,  0,  0],
  rates: [1.0, 1.0, 2.0, 2.0, 1.0, 0.5, 1.15, 1.2],
  buffs: [  0,   0,   0,   0,   0,   0,    0,   1]
)
custom_actor = CustomFormulaActor.new(
  2, "Custom",
  base:  [400, 50, 35, 30, 30, 30, 30, 30],
  equip: [  0,  0,  0,  0,  0,  0,  0,  0],
  plus:  [  0,  0,  0,  0,  0,  0,  0,  0],
  rates: [1.0, 1.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0],
  buffs: [  0,   0,   0,   0,   0,   0,   0,   0]
)

$data_system = FakeSystem.new([""], [""])
$game_variables = FakeVars.new
$game_switches = FakeSw.new
$game_map = FakeMap.new(1)
$game_party = FakeParty.new([actor, custom_actor])

# 1. Rate = 2.0: 100 -> 120 must add +10 (not +20)
assert_eq(actor.param(2), 100)
actor.reset_counts!
r = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:atk", "value" => 120 })
assert_eq(r["type"], "EDITOR_SET_RESULT")
assert_eq(r["body"]["entry"]["value"], 120, "100 -> 120 display value")
assert_eq(actor.param(2), 120, "actual actor.param(2)")
assert_eq(actor.perm_plus(2), 10, "permanent bonus must increase by +10, not +20")
assert_eq(actor.add_param_calls, 1, "add_param called once")

# 2. Unreachable target under rate = 2.0: 120 -> 121 must fail cleanly without calling add_param
actor.reset_counts!
r_bad = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:atk", "value" => 121 })
assert_eq(r_bad["type"], "ERROR", "unreachable 121 under 2.0x must be rejected")
assert_eq(r_bad["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(actor.param(2), 120, "display unchanged after unreachable rejection")
assert_eq(actor.perm_plus(2), 10, "permanent bonus unchanged after unreachable rejection")
assert_eq(actor.add_param_calls, 0, "add_param must not be called for unreachable target")
assert_eq(actor.refresh_calls, 0, "refresh must not be triggered for unreachable target")

# 3. Target == param_max (999) reachable via clamping under rate = 2.0
actor.reset_counts!
r_cap = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:atk", "value" => 999 })
assert_eq(r_cap["body"]["entry"]["value"], 999)
assert_eq(actor.perm_plus(2), 450, "minimum delta to hit 999 cap at 2.0x is +440 -> perm_plus=450")
assert_eq(actor.add_param_calls, 1)

# 4. Target == current value must be a no-op (0 add_param / 0 refresh calls)
actor.reset_counts!
r_noop = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:atk", "value" => 999 })
assert_eq(r_noop["body"]["entry"]["value"], 999)
assert_eq(actor.perm_plus(2), 450)
assert_eq(actor.add_param_calls, 0, "equal target must not call add_param")
assert_eq(actor.refresh_calls, 0, "equal target must not trigger refresh")

# 5. Currently capped at param_max=999 (base+equip+plus=700, 2.0x -> 1400 -> 999), lower to 900
assert_eq(actor.param(3), 999)
actor.reset_counts!
r_low = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:def", "value" => 900 })
assert_eq(r_low["body"]["entry"]["value"], 900, "lowering from cap must land on exact 900")
assert_eq(actor.param(3), 900)
assert_eq(actor.perm_plus(3), 300, "lowering 700->450 subtracts 250 from perm_plus 550->300")
assert_eq(actor.add_param_calls, 1)

# 6. Rate = 1.0 (50 -> 85)
actor.reset_counts!
r_one = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mat", "value" => 85 })
assert_eq(r_one["body"]["entry"]["value"], 85)
assert_eq(actor.perm_plus(4), 35)
assert_eq(actor.add_param_calls, 1)

# 7. Rate < 1.0 (0.5x): raising and lowering pick minimum-abs delta accounting for truncation
assert_eq(actor.param(5), 25)
actor.reset_counts!
r_up = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mdf", "value" => 30 })
assert_eq(r_up["body"]["entry"]["value"], 30)
assert_eq(actor.perm_plus(5), 10, "50->60 at 0.5x gives 30 with min abs delta +10")
assert_eq(actor.add_param_calls, 1)

actor.reset_counts!
r_dn = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mdf", "value" => 25 })
assert_eq(r_dn["body"]["entry"]["value"], 25)
assert_eq(actor.perm_plus(5), 1, "60->51 at 0.5x gives 25.5.to_i==25 with min abs delta -9 (not -10)")
assert_eq(actor.add_param_calls, 1)

actor.reset_counts!
r_min = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mdf", "value" => 1 })
assert_eq(r_min["body"]["entry"]["value"], 1)
assert_eq(actor.perm_plus(5), -47, "51->3 at 0.5x gives 1.5.to_i==1 with min abs delta -48")
assert_eq(actor.add_param_calls, 1)

# 8. IEEE-754 float rounding edge case (rate=1.15: 100*1.15 == 114.99999999999999 -> 114, 101*1.15 == 116.15 -> 116; 115 unreachable!)
actor.reset_counts!
r_f_unreach = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:agi", "value" => 115 })
assert_eq(r_f_unreach["type"], "ERROR", "115 unreachable at 1.15x due to IEEE-754 truncation")
assert_eq(r_f_unreach["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(actor.add_param_calls, 0)
r_f_ok = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:agi", "value" => 114 })
assert_eq(r_f_ok["body"]["entry"]["value"], 114)
assert_eq(actor.perm_plus(6), 90, "10->100 at 1.15x gives 114.99999999999999.to_i==114 with delta +90")
assert_eq(actor.add_param_calls, 1)

# 9. Feature rate (1.2) * buff rate (1.25) = 1.5: 30 -> 45 adds +10
assert_eq(actor.param(7), 30)
actor.reset_counts!
r_buff = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:luk", "value" => 45 })
assert_eq(r_buff["body"]["entry"]["value"], 45)
assert_eq(actor.perm_plus(7), 10)
assert_eq(actor.add_param_calls, 1)

# 10. Zero multiplier: equal value succeeds as no-op; different value rejected
actor.set_rate(7, 0.0)
assert_eq(actor.param(7), 1)
actor.reset_counts!
r_z_noop = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:luk", "value" => 1 })
assert_eq(r_z_noop["body"]["entry"]["value"], 1)
assert_eq(actor.add_param_calls, 0)
r_z_bad = call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:luk", "value" => 2 })
assert_eq(r_z_bad["type"], "ERROR")
assert_eq(r_z_bad["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(actor.add_param_calls, 0)

# 11. Custom-formula actor: derived params are read-only (unsupported) and reject writes; hp/mp/tp/level/exp remain editable
c_entries = call_editor(3, "EDITOR_ENTRIES", { "category" => "actors:2", "query" => "", "offset" => 0, "limit" => 40 })
c_atk = c_entries["body"]["entries"].find { |e| e["id"] == "2:atk" }
c_hp = c_entries["body"]["entries"].find { |e| e["id"] == "2:hp" }
assert_eq(c_atk["valueType"], "unsupported", "custom-formula derived param must be read-only unsupported")
assert_eq(c_atk["value"], nil)
assert_eq(c_hp["valueType"], "number", "hp on custom-formula actor remains editable")
custom_actor.reset_counts!
c_err = call_editor(3, "EDITOR_SET", { "category" => "actors:2", "id" => "2:atk", "value" => 150 })
assert_eq(c_err["type"], "ERROR")
assert_eq(c_err["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(custom_actor.add_param_calls, 0)

# 12. HP/MP/TP/Level/Exp continue to use their dedicated setters (not add_param)
actor.reset_counts!
assert_eq(call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:hp", "value" => 250 })["body"]["entry"]["value"], 250)
assert_eq(call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:mp", "value" => 55 })["body"]["entry"]["value"], 55)
assert_eq(call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:tp", "value" => 80 })["body"]["entry"]["value"], 80)
assert_eq(call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:level", "value" => 12 })["body"]["entry"]["value"], 12)
assert_eq(call_editor(3, "EDITOR_SET", { "category" => "actors:1", "id" => "1:exp", "value" => 1234 })["body"]["entry"]["value"], 1234)
assert_eq([actor.hp_calls, actor.mp_calls, actor.tp_calls, actor.level_calls, actor.exp_calls], [1, 1, 1, 1, 1])
assert_eq(actor.add_param_calls, 0, "HP/MP/TP/Level/Exp must not call add_param")

# 13. Non-integer param_max, missing param_max, raising param_rate, Float param, and inverted bounds
#     must degrade ONLY the unverifiable field(s) to read-only unsupported without fabricating bounds or crashing.
class EdgeFormulaActor < Rgss3FormulaActor
  def param_max(i)
    return 999.0 if i == 2   # Float bound -> must NOT fall back to 999_999
    return 0 if i == 3       # Inverted (min 1 > max 0)
    super
  end
  def param_rate(i)
    raise ArgumentError, "custom param_rate arity" if i == 4
    super
  end
  def param(i)
    return 50.7 if i == 5    # Float return -> non-standard
    super
  end
end

class NoBoundsActor
  attr_reader :id, :name, :hp, :mp, :tp, :level, :exp, :add_param_calls
  def initialize
    @id = 4; @name = "NoBounds"; @hp = 50; @mp = 10; @tp = 0; @level = 1; @exp = 0
    @plus = [0] * 8; @add_param_calls = 0
  end
  def mhp; 100; end; def mmp; 50; end; def max_tp; 100; end; def max_level; 99; end
  def hp=(v); @hp = v; end; def mp=(v); @mp = v; end; def tp=(v); @tp = v; end
  def change_level(v, _); @level = v; end; def change_exp(v, _); @exp = v; end
  def param_base(_i); 50; end
  def param_plus(i); @plus[i]; end
  def param_rate(_i); 1.0; end
  def param_buff_rate(_i); 1.0; end
  def param(i); [[50 + @plus[i], 999].min, 1].max.to_i; end
  def add_param(i, d); @add_param_calls += 1; @plus[i] += d; end
end

edge_actor = EdgeFormulaActor.new(
  3, "Edge",
  base:  [400, 50, 50, 50, 50, 50, 50, 50],
  equip: [0] * 8, plus: [0] * 8, rates: [1.0] * 8, buffs: [0] * 8
)
nobounds_actor = NoBoundsActor.new
$game_party = FakeParty.new([actor, custom_actor, edge_actor, nobounds_actor])

edge_rows = call_editor(3, "EDITOR_ENTRIES", { "category" => "actors:3", "query" => "", "offset" => 0, "limit" => 40 })
assert_eq(edge_rows["type"], "EDITOR_ENTRIES_RESULT", "raising param_rate must not crash actors listing")
by_id = edge_rows["body"]["entries"].each_with_object({}) { |r, h| h[r["id"]] = r }
assert_eq(by_id["3:atk"]["valueType"], "unsupported", "Float param_max must not fabricate 999999")
assert_eq(by_id["3:def"]["valueType"], "unsupported", "inverted param_min > param_max must be unsupported")
assert_eq(by_id["3:mat"]["valueType"], "unsupported", "raising param_rate must degrade to unsupported")
assert_eq(by_id["3:mdf"]["valueType"], "unsupported", "Float param() return must be unsupported")
assert_eq(by_id["3:agi"]["valueType"], "number", "unaffected standard param stays editable")
assert_eq(by_id["3:agi"]["value"], 50)
edge_actor.reset_counts!
edge_bad = call_editor(3, "EDITOR_SET", { "category" => "actors:3", "id" => "3:atk", "value" => 5000 })
assert_eq(edge_bad["type"], "ERROR")
assert_eq(edge_bad["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(edge_actor.add_param_calls, 0)

nb_rows = call_editor(3, "EDITOR_ENTRIES", { "category" => "actors:4", "query" => "atk", "offset" => 0, "limit" => 40 })
assert_eq(nb_rows["body"]["entries"][0]["valueType"], "unsupported", "missing param_min/param_max must be unsupported")
nb_bad = call_editor(3, "EDITOR_SET", { "category" => "actors:4", "id" => "4:atk", "value" => 5000 })
assert_eq(nb_bad["type"], "ERROR")
assert_eq(nb_bad["body"]["code"], "RPG_GAME_EDITOR_INVALID")
assert_eq(nobounds_actor.add_param_calls, 0)

puts "VX_ACE_PARAM_OK"
'''
        result = subprocess.run(
            ["ruby", "-e", harness, str(script_path)],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + "\n" + result.stdout)
        self.assertIn("VX_ACE_PARAM_OK", result.stdout)

    def test_editor_mailbox_ownership_and_cleanup_interleaving(self) -> None:
        patcher = load_patcher()
        script_bytes = (RECIPE / "game-editor.rb").read_bytes()
        util_h = patcher.patch_binding_util_h((ROOT / "mkxp-z/binding-sandbox/binding-util.h").read_text(encoding="utf-8"))
        util_cpp = patcher.patch_binding_util_cpp(
            (ROOT / "mkxp-z/binding-sandbox/binding-util.cpp").read_text(encoding="utf-8"),
            script_bytes,
        )
        core_cpp = patcher.patch_core_cpp((ROOT / "mkxp-z/src/core.cpp").read_text(encoding="utf-8"))

        struct_start = util_h.index("    struct _sandbox_yield_run_editor : boost::asio::coroutine {")
        struct_end = util_h.index("    };", struct_start) + len("    };")
        editor_struct = util_h[struct_start:struct_end] + "\n"

        coro_start = util_cpp.index("void _sandbox_yield_run_editor::operator()() {")
        coro_end = util_cpp.index("\n}\n", util_cpp.index("void _sandbox_yield_run_editor::end() noexcept {")) + 3
        editor_coro = util_cpp[coro_start:coro_end]

        deinit_start = core_cpp.index("static void deinit_sandbox() {\n") + len("static void deinit_sandbox() {\n")
        deinit_end = core_cpp.index("    bool shared_state_was_initialized", deinit_start)
        deinit_editor = core_cpp[deinit_start:deinit_end]

        poll_start = core_cpp.index('extern "C" void mkxp_runtime_poll_editor(void) {')
        poll_end = core_cpp.index("#endif\n\nextern \"C\" RETRO_API void retro_unload_game()", poll_start)
        poll_editor = core_cpp[poll_start:poll_end]

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "actual-editor-struct.inc").write_text(editor_struct, encoding="utf-8")
            (work / "actual-editor-coro.inc").write_text(editor_coro, encoding="utf-8")
            (work / "actual-deinit-editor.inc").write_text(deinit_editor, encoding="utf-8")
            (work / "actual-poll-editor.inc").write_text(poll_editor, encoding="utf-8")
            status_obj = work / "runtime-status.o"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-c", str(RECIPE / "runtime-status.c"), "-o", str(status_obj)],
                check=True, capture_output=True, text=True,
            )
            binary = work / "test-mailbox"
            compiled = subprocess.run(
                [
                    "c++", "-std=c++17", "-pthread", "-Wall", "-Wextra", "-Werror",
                    "-I", str(work), "-I", str(RECIPE),
                    str(RECIPE / "test-game-editor-mailbox.cpp"), str(status_obj),
                    "-o", str(binary),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            run = subprocess.run([str(binary)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + "\n" + run.stderr)
            self.assertIn("MAILBOX_INTERLEAVING_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()

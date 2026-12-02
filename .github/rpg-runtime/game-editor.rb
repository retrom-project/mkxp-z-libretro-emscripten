# encoding: utf-8
# Host-independent RGSS1/2/3 live game editor executed inside the mkxp-z sandbox.
module ::MkxpRuntimeEditor
  MAX_SAFE_INTEGER = 9_007_199_254_740_991
  MAX_PAGE_BYTES = 48 * 1024
  MAX_VAR_DEPTH = 16
  MAX_VAR_PATHS = 16_384
  MAX_MAP_CACHE = 3
  MAX_JSON_DEPTH = 32
  TOKEN_RE = /\A[a-z0-9:_-]{1,60}\z/
  SELF_SWITCH_KEYS = %w[A B C D].freeze
  UNSUPPORTED_HASH_KEY_LABEL = "不支持的键".freeze
  OBJ_INSTANCE_OF = ::Kernel.instance_method(:instance_of?)
  OBJ_FROZEN = ::Kernel.instance_method(:frozen?)

  CATEGORIES = [
    ["gold", "金币"],
    ["items", "道具"],
    ["weapons", "武器"],
    ["armors", "护甲"],
    ["variables", "变量"],
    ["switches", "开关"],
    ["actors", "角色"],
    ["skills", "技能"],
    ["states", "状态"],
    ["classes", "职业"],
    ["party", "队伍成员"],
    ["self_switches", "事件独立开关"]
  ].freeze

  CATEGORY_IDS = CATEGORIES.map(&:first).freeze
  GROUPED_CATEGORIES = %w[actors skills states classes].freeze

  class EditorError < StandardError
    attr_reader :code
    def initialize(code)
      super(code)
      @code = code
    end
  end

  module Json
    module_function

    def parse(str)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless str.is_a?(String)
      s = str.encoding == Encoding::UTF_8 ? str : str.dup.force_encoding(Encoding::UTF_8)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless s.valid_encoding?
      parser = Parser.new(s)
      val = parser.parse_value(0)
      parser.skip_ws
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless parser.eof?
      val
    end

    def dump(val)
      buf = "".dup.force_encoding(Encoding::UTF_8)
      write_value(val, buf, 0)
      buf
    end

    def write_value(val, buf, depth)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") if depth > MAX_JSON_DEPTH
      case val
      when NilClass
        buf << "null"
      when TrueClass
        buf << "true"
      when FalseClass
        buf << "false"
      when Integer
        buf << val.to_s
      when Float
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless val.finite?
        buf << val.to_s
      when String
        write_string(val, buf)
      when Array
        buf << "["
        val.each_with_index do |item, idx|
          buf << "," if idx > 0
          write_value(item, buf, depth + 1)
        end
        buf << "]"
      when Hash
        buf << "{"
        first = true
        val.each do |k, v|
          buf << "," unless first
          first = false
          write_string(k.to_s, buf)
          buf << ":"
          write_value(v, buf, depth + 1)
        end
        buf << "}"
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
    end

    def write_string(str, buf)
      s = MkxpRuntimeEditor.safe_utf8(str)
      buf << '"'
      s.each_char do |ch|
        code = ch.ord
        case code
        when 0x22 then buf << '\"'
        when 0x5C then buf << '\\\\'
        when 0x08 then buf << '\b'
        when 0x0C then buf << '\f'
        when 0x0A then buf << '\n'
        when 0x0D then buf << '\r'
        when 0x09 then buf << '\t'
        else
          if code < 0x20
            buf << sprintf("\\u%04x", code)
          else
            buf << ch
          end
        end
      end
      buf << '"'
    end

    class Parser
      def initialize(str)
        @str = str
        @pos = 0
        @len = str.length
      end

      def eof?
        @pos >= @len
      end

      def skip_ws
        while @pos < @len
          ch = @str[@pos]
          break unless ch == " " || ch == "\t" || ch == "\n" || ch == "\r"
          @pos += 1
        end
      end

      def parse_value(depth)
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") if depth > MAX_JSON_DEPTH
        skip_ws
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") if eof?
        case @str[@pos]
        when "{" then parse_object(depth + 1)
        when "[" then parse_array(depth + 1)
        when '"' then parse_string
        when "t" then parse_literal("true", true)
        when "f" then parse_literal("false", false)
        when "n" then parse_literal("null", nil)
        when "-", "0".."9" then parse_number
        else
          raise EditorError.new("RPG_GAME_EDITOR_INVALID")
        end
      end

      private

      def parse_literal(lit, value)
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless @str[@pos, lit.length] == lit
        @pos += lit.length
        value
      end

      def parse_object(depth)
        @pos += 1
        obj = {}
        skip_ws
        if @pos < @len && @str[@pos] == "}"
          @pos += 1
          return obj
        end
        loop do
          skip_ws
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless @pos < @len && @str[@pos] == '"'
          key = parse_string
          skip_ws
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless @pos < @len && @str[@pos] == ":"
          @pos += 1
          obj[key] = parse_value(depth)
          skip_ws
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") if eof?
          if @str[@pos] == "}"
            @pos += 1
            return obj
          elsif @str[@pos] == ","
            @pos += 1
          else
            raise EditorError.new("RPG_GAME_EDITOR_INVALID")
          end
        end
      end

      def parse_array(depth)
        @pos += 1
        arr = []
        skip_ws
        if @pos < @len && @str[@pos] == "]"
          @pos += 1
          return arr
        end
        loop do
          arr << parse_value(depth)
          skip_ws
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") if eof?
          if @str[@pos] == "]"
            @pos += 1
            return arr
          elsif @str[@pos] == ","
            @pos += 1
          else
            raise EditorError.new("RPG_GAME_EDITOR_INVALID")
          end
        end
      end

      def parse_string
        @pos += 1
        out = "".dup.force_encoding(Encoding::UTF_8)
        while @pos < @len
          ch = @str[@pos]
          if ch == '"'
            @pos += 1
            return out
          elsif ch == "\\"
            @pos += 1
            raise EditorError.new("RPG_GAME_EDITOR_INVALID") if eof?
            esc = @str[@pos]
            @pos += 1
            case esc
            when '"' then out << '"'
            when "\\" then out << "\\"
            when "/" then out << "/"
            when "b" then out << "\b"
            when "f" then out << "\f"
            when "n" then out << "\n"
            when "r" then out << "\r"
            when "t" then out << "\t"
            when "u"
              hex = @str[@pos, 4]
              raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless hex && hex =~ /\A[0-9a-fA-F]{4}\z/
              @pos += 4
              code = hex.to_i(16)
              if code >= 0xD800 && code <= 0xDBFF
                raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless @str[@pos, 2] == "\\u"
                hex2 = @str[@pos + 2, 4]
                raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless hex2 && hex2 =~ /\A[0-9a-fA-F]{4}\z/
                low = hex2.to_i(16)
                raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless low >= 0xDC00 && low <= 0xDFFF
                @pos += 6
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
              elsif code >= 0xDC00 && code <= 0xDFFF
                raise EditorError.new("RPG_GAME_EDITOR_INVALID")
              end
              out << code.chr(Encoding::UTF_8)
            else
              raise EditorError.new("RPG_GAME_EDITOR_INVALID")
            end
          else
            raise EditorError.new("RPG_GAME_EDITOR_INVALID") if ch.ord < 0x20
            out << ch
            @pos += 1
          end
        end
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end

      def parse_number
        start = @pos
        @pos += 1 if @str[@pos] == "-"
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") if eof?
        if @str[@pos] == "0"
          @pos += 1
        elsif @str[@pos] >= "1" && @str[@pos] <= "9"
          @pos += 1 while @pos < @len && @str[@pos] >= "0" && @str[@pos] <= "9"
        else
          raise EditorError.new("RPG_GAME_EDITOR_INVALID")
        end
        is_float = false
        if @pos < @len && @str[@pos] == "."
          is_float = true
          @pos += 1
          digits = @pos
          @pos += 1 while @pos < @len && @str[@pos] >= "0" && @str[@pos] <= "9"
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") if @pos == digits
        end
        if @pos < @len && (@str[@pos] == "e" || @str[@pos] == "E")
          is_float = true
          @pos += 1
          @pos += 1 if @pos < @len && (@str[@pos] == "+" || @str[@pos] == "-")
          digits = @pos
          @pos += 1 while @pos < @len && @str[@pos] >= "0" && @str[@pos] <= "9"
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") if @pos == digits
        end
        token = @str[start...@pos]
        val = is_float ? token.to_f : token.to_i
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") if val.is_a?(Float) && !val.finite?
        val
      end
    end
  end

  class << self
    def dispatch(request_json, rgss_ver)
      @rgss_ver = rgss_ver.to_i
      @rgss_ver = 1 unless [1, 2, 3].include?(@rgss_ver)
      sync_session
      req = Json.parse(request_json)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless req.is_a?(Hash)
      type = req["type"]
      body = req["body"]
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless type.is_a?(String) && body.is_a?(Hash)
      res_type, res_body = handle(type, body)
      Json.dump({ "type" => res_type, "body" => res_body })
    rescue EditorError => e
      Json.dump({ "type" => "ERROR", "body" => { "code" => e.code } })
    rescue Exception => e
      begin
        $stderr.puts("[mkxp-z editor] #{e.class}: #{e.message}")
      rescue Exception
        nil
      end
      Json.dump({ "type" => "ERROR", "body" => { "code" => "RPG_GAME_EDITOR_UNAVAILABLE" } })
    end

    def reset_state!
      @session_vars_id = nil
      @session_system_id = nil
      @var_paths = {}
      @var_identities = {}
      @map_infos_cache = nil
      @map_cache = {}
      @map_cache_order = []
    end

    def safe_utf8(str)
      return "" unless str.is_a?(String)
      return str if str.encoding == Encoding::UTF_8 && str.valid_encoding?
      dup = str.dup.force_encoding(Encoding::UTF_8)
      return dup if dup.valid_encoding?
      str.encode(Encoding::UTF_8, invalid: :replace, undef: :replace, replace: "?")
    rescue Exception
      str.bytes.map { |b| b < 128 ? b.chr : "?" }.join.force_encoding(Encoding::UTF_8)
    end

    private

    def sync_session
      @var_paths ||= {}
      @var_identities ||= {}
      @map_cache ||= {}
      @map_cache_order ||= []
      vars_id = $game_variables ? $game_variables.object_id : nil
      if vars_id != @session_vars_id
        @session_vars_id = vars_id
        @var_paths = {}
        @var_identities = {}
        @map_cache = {}
        @map_cache_order = []
      end
      sys_id = $data_system ? $data_system.object_id : nil
      if sys_id != @session_system_id
        @session_system_id = sys_id
        @map_infos_cache = nil
      end
    end

    def handle(type, body)
      case type
      when "EDITOR_CATEGORIES"
        ["EDITOR_CATEGORIES_RESULT", { "categories" => list_categories }]
      when "EDITOR_ENTRIES"
        ["EDITOR_ENTRIES_RESULT", list_entries(body)]
      when "EDITOR_SET"
        ["EDITOR_SET_RESULT", set_entry(body)]
      when "EDITOR_SELF_SWITCH_MAPS"
        ["EDITOR_SELF_SWITCH_MAPS_RESULT", list_maps(body)]
      when "EDITOR_SELF_SWITCH_EVENTS"
        ["EDITOR_SELF_SWITCH_EVENTS_RESULT", list_events(body)]
      when "EDITOR_SELF_SWITCH_SET"
        ["EDITOR_SELF_SWITCH_SET_RESULT", set_self_switch(body)]
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
    end

    def on_title_scene?
      return false unless defined?(Scene_Title) && Scene_Title.is_a?(Class)
      if defined?(SceneManager) && SceneManager.respond_to?(:scene)
        return true if SceneManager.scene.is_a?(Scene_Title)
      end
      return true if defined?($scene) && $scene.is_a?(Scene_Title)
      false
    end

    def editor_ready?
      return false if on_title_scene?
      !!($game_party && $game_variables && $game_switches && $data_system &&
         $game_map && $game_map.respond_to?(:map_id) &&
         (mid = $game_map.map_id).is_a?(Integer) && mid > 0)
    end

    def require_ready!
      raise EditorError.new("RPG_GAME_EDITOR_NOT_READY") unless editor_ready?
    end

    def data_ext
      @rgss_ver == 1 ? "rxdata" : @rgss_ver == 2 ? "rvdata" : "rvdata2"
    end

    def plain_nil?(val)
      nil.equal?(val)
    end

    def plain_bool?(val)
      true.equal?(val) || false.equal?(val)
    end

    def plain_string?(val)
      ::String === val && OBJ_INSTANCE_OF.bind_call(val, ::String)
    end

    def plain_array?(val)
      ::Array === val && OBJ_INSTANCE_OF.bind_call(val, ::Array)
    end

    def plain_hash?(val)
      ::Hash === val && OBJ_INSTANCE_OF.bind_call(val, ::Hash)
    end

    def safe_int?(val)
      ::Integer === val && val.abs <= MAX_SAFE_INTEGER
    end

    def safe_num?(val)
      (::Integer === val || (::Float === val && val.finite?)) && val.abs <= MAX_SAFE_INTEGER
    end

    def utf16_length(str)
      units = 0
      str.each_codepoint { |cp| units += cp > 0xFFFF ? 2 : 1 }
      units
    end

    def truncate_utf16(str, max_units)
      units = 0
      out = "".dup.force_encoding(Encoding::UTF_8)
      str.each_char do |ch|
        w = ch.ord > 0xFFFF ? 2 : 1
        break if units + w > max_units
        out << ch
        units += w
      end
      out
    end

    def valid_utf8_string?(val)
      return false unless plain_string?(val)
      if val.encoding == Encoding::UTF_8
        val.valid_encoding? && utf16_length(val) <= 500
      elsif val.encoding == Encoding::ASCII_8BIT
        copy = val.dup.force_encoding(Encoding::UTF_8)
        copy.valid_encoding? && utf16_length(copy) <= 500
      else
        utf = val.encode(Encoding::UTF_8)
        utf.valid_encoding? && utf16_length(utf) <= 500
      end
    rescue Exception
      false
    end

    def variable_scalar_kind(val)
      return :number if safe_num?(val)
      return :boolean if plain_bool?(val)
      return :text if valid_utf8_string?(val)
      nil
    end

    def normalize_text(val)
      if val.encoding == Encoding::UTF_8
        val
      elsif val.encoding == Encoding::ASCII_8BIT
        val.dup.force_encoding(Encoding::UTF_8)
      else
        val.encode(Encoding::UTF_8)
      end
    end

    def encode_variable_string(current, new_value)
      utf8 = normalize_text(new_value)
      enc = current.encoding
      if enc == Encoding::UTF_8
        utf8
      elsif enc == Encoding::ASCII_8BIT
        utf8.dup.force_encoding(Encoding::ASCII_8BIT)
      else
        utf8.encode(enc)
      end
    rescue Exception
      raise EditorError.new("RPG_GAME_EDITOR_INVALID")
    end

    def make_label(text, fallback, max_len = 160)
      trimmed = safe_utf8(text.to_s).strip
      out = trimmed.empty? ? fallback : trimmed
      truncated = truncate_utf16(out, max_len)
      truncated.empty? ? truncate_utf16(fallback.to_s, max_len) : truncated
    end

    def entry_hash(id, label, value, min = nil, max = nil, step = nil)
      name = make_label(label, id, 160)
      if safe_int?(value)
        h = { "id" => id, "label" => name, "value" => value, "valueType" => "number" }
        h["min"] = min unless min.nil?
        h["max"] = max unless max.nil?
        h["step"] = step unless step.nil?
        h
      elsif plain_bool?(value)
        { "id" => id, "label" => name, "value" => value, "valueType" => "boolean" }
      elsif valid_utf8_string?(value)
        { "id" => id, "label" => name, "value" => normalize_text(value), "valueType" => "text" }
      else
        { "id" => id, "label" => name, "value" => nil, "valueType" => "unsupported" }
      end
    end

    def party_members(all: false)
      party = $game_party
      return nil unless party
      list =
        if all && party.respond_to?(:all_members)
          party.all_members
        elsif party.respond_to?(:members)
          party.members
        elsif party.respond_to?(:actors)
          party.actors
        else
          return nil
        end
      list.is_a?(Array) ? list.compact : nil
    end

    def actor_id_of(actor)
      return nil unless actor
      id = actor.respond_to?(:id) ? actor.id : (actor.respond_to?(:actor_id) ? actor.actor_id : nil)
      id.is_a?(Integer) && id >= 1 ? id : nil
    end

    def actor_name_of(actor, id)
      raw = actor && actor.respond_to?(:name) ? actor.name : ""
      make_label(raw, "角色 #{id}", 160)
    end

    def actor_supports_category?(actor, category)
      case category
      when "skills" then actor.respond_to?(:skill_learn?)
      when "states" then actor.respond_to?(:state?)
      when "classes" then actor.respond_to?(:class_id)
      else true
      end
    end

    def party_groups(category)
      return [] unless editor_ready?
      members = party_members(all: false)
      return [] unless members
      seen = {}
      groups = []
      members.each do |actor|
        id = actor_id_of(actor)
        next unless id && !seen[id] && actor_supports_category?(actor, category)
        seen[id] = true
        groups << { "id" => "#{category}:#{id}", "label" => actor_name_of(actor, id) }
        break if groups.length >= 64
      end
      groups
    end

    def list_categories
      CATEGORIES.map do |id, label|
        if GROUPED_CATEGORIES.include?(id)
          { "id" => id, "label" => label, "groups" => party_groups(id) }
        else
          { "id" => id, "label" => label }
        end
      end
    end

    def validate_page_args(body)
      query = body["query"]
      offset = body["offset"]
      limit = body["limit"]
      unless query.is_a?(String) && utf16_length(query) <= 80 &&
             offset.is_a?(Integer) && offset >= 0 &&
             limit.is_a?(Integer) && limit >= 1 && limit <= 40
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
      [query.strip.downcase, offset, limit]
    end

    def page_items(rows, offset, limit, key_name)
      slice = rows[offset, limit] || []
      out = []
      bytes = 0
      slice.each do |row|
        size = Json.dump(row).bytesize + 1
        break if !out.empty? && bytes + size > MAX_PAGE_BYTES
        bytes += size
        out << row
      end
      next_offset = offset + out.length
      { key_name => out, "nextOffset" => next_offset < rows.length ? next_offset : nil }
    end

    def mark_map_refresh
      $game_map.need_refresh = true if $game_map && $game_map.respond_to?(:need_refresh=)
    end

    # --- Gold & Inventory ---

    def gold_max
      party = $game_party
      if party.respond_to?(:max_gold)
        val = party.max_gold
        return val if safe_int?(val) && val >= 0
      end
      9_999_999
    end

    def item_source(category)
      case category
      when "items" then $data_items
      when "weapons" then $data_weapons
      when "armors" then $data_armors
      else nil
      end
    end

    def item_count(category, item)
      party = $game_party
      if @rgss_ver == 1
        case category
        when "items" then party.item_number(item.id)
        when "weapons" then party.weapon_number(item.id)
        when "armors" then party.armor_number(item.id)
        end
      else
        party.item_number(item)
      end
    end

    def item_max(item)
      party = $game_party
      if @rgss_ver >= 2 && party.respond_to?(:max_item_number)
        val = party.max_item_number(item)
        return val if safe_int?(val) && val >= 0
      end
      99
    end

    def set_item_count(category, item, target)
      party = $game_party
      delta = target - item_count(category, item)
      return if delta == 0
      if @rgss_ver == 1
        case category
        when "items" then party.gain_item(item.id, delta)
        when "weapons" then party.gain_weapon(item.id, delta)
        when "armors" then party.gain_armor(item.id, delta)
        end
      else
        arity = party.method(:gain_item).arity
        if arity >= 3 || arity <= -3 || arity == -1
          party.gain_item(item, delta, false)
        else
          party.gain_item(item, delta)
        end
      end
    end

    def inventory_rows(category)
      source = item_source(category)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless source.is_a?(Array)
      fallback = category == "items" ? "道具" : category == "weapons" ? "武器" : "护甲"
      named = []
      unnamed = []
      (1...source.length).each do |idx|
        item = source[idx]
        next unless item && item.respond_to?(:id) && item.id == idx
        raw_name = item.respond_to?(:name) ? safe_utf8(item.name.to_s).strip : ""
        label = raw_name.empty? ? "#{fallback} #{item.id}" : raw_name
        row = entry_hash(item.id.to_s, label, item_count(category, item), 0, item_max(item))
        (raw_name.empty? ? unnamed : named) << row
      end
      named + unnamed
    end

    # --- Variables (including nested Array & Hash collections) ---

    def variable_names
      names = $data_system.respond_to?(:variables) ? $data_system.variables : nil
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless names.is_a?(Array) && $game_variables.respond_to?(:[])
      names
    end

    def valid_variable_id?(id)
      names = $data_system && $data_system.respond_to?(:variables) ? $data_system.variables : nil
      id.is_a?(Integer) && id > 0 && names.is_a?(Array) && id < names.length
    end

    def collection?(val)
      plain_array?(val) || plain_hash?(val)
    end

    def describe_variable(id, label, value, depth, read_only: false, unsupported_key: false)
      name = make_label(label, id, 160)
      if unsupported_key
        return { "id" => id, "label" => name, "value" => nil, "valueType" => "unsupported" }
      end
      if plain_nil?(value)
        return { "id" => id, "label" => name, "value" => nil, "valueType" => "null" }
      end
      if collection?(value) && depth < MAX_VAR_DEPTH
        kind_label = plain_array?(value) ? "数组" : "对象"
        return {
          "id" => id,
          "label" => name,
          "value" => "#{kind_label} · #{value.size} 项",
          "valueType" => "collection",
          "children" => "variables:#{id}"
        }
      end
      if read_only
        return { "id" => id, "label" => name, "value" => nil, "valueType" => "unsupported" }
      end
      case variable_scalar_kind(value)
      when :number
        {
          "id" => id,
          "label" => name,
          "value" => value,
          "valueType" => "number",
          "min" => -MAX_SAFE_INTEGER,
          "max" => MAX_SAFE_INTEGER,
          "step" => "any"
        }
      when :boolean
        { "id" => id, "label" => name, "value" => value, "valueType" => "boolean" }
      when :text
        { "id" => id, "label" => name, "value" => normalize_text(value), "valueType" => "text" }
      else
        { "id" => id, "label" => name, "value" => nil, "valueType" => "unsupported" }
      end
    end

    def register_var_path(root, steps, category, label)
      identity = [root, steps.map { |kind, key| [kind, key.class.name, key] }]
      existing = @var_identities[identity]
      return existing if existing
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") if @var_paths.size >= MAX_VAR_PATHS
      id = "#{root}:#{@var_paths.size + 1}"
      @var_paths[id] = { root: root, steps: steps, category: category, label: label }
      @var_identities[identity] = id
      id
    end

    def path_for_var(id)
      return @var_paths[id] if @var_paths.key?(id)
      if id =~ /\A[1-9]\d*\z/ && valid_variable_id?(id.to_i)
        return { root: id.to_i, steps: [], category: "variables", label: id }
      end
      raise EditorError.new("RPG_GAME_EDITOR_INVALID")
    end

    def read_var_path(root_val, steps)
      val = root_val
      steps.each do |kind, key|
        if kind == :array
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless plain_array?(val) && ::Integer === key && key >= 0 && key < val.length
          val = val[key]
        elsif kind == :hash
          raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless plain_hash?(val) && val.key?(key)
          val = val[key]
        else
          raise EditorError.new("RPG_GAME_EDITOR_INVALID")
        end
      end
      val
    end

    def replace_var_path(current, steps, new_value)
      return new_value if steps.empty?
      kind, key = steps[0]
      tail = steps[1..-1]
      if kind == :array
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless plain_array?(current) && !OBJ_FROZEN.bind_call(current) && ::Integer === key && key >= 0 && key < current.length
        copy = current.dup
        copy[key] = replace_var_path(copy[key], tail, new_value)
        copy
      elsif kind == :hash
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless plain_hash?(current) && !OBJ_FROZEN.bind_call(current) && current.key?(key)
        copy = current.dup
        copy[key] = replace_var_path(copy[key], tail, new_value)
        copy
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
    end

    def valid_variable_write?(current, new_value)
      kind = variable_scalar_kind(current)
      !kind.nil? && kind == variable_scalar_kind(new_value)
    end

    def variable_root_rows
      names = variable_names
      named = []
      unnamed = []
      (1...names.length).each do |id|
        raw = safe_utf8(names[id].to_s).strip
        label = raw.empty? ? "变量 #{id}" : raw
        row = describe_variable(id.to_s, label, $game_variables[id], 0)
        (raw.empty? ? unnamed : named) << row
      end
      named + unnamed
    end

    def path_ancestor_frozen?(root_val, steps)
      val = root_val
      return true unless collection?(val)
      return true if OBJ_FROZEN.bind_call(val)
      steps.each do |kind, key|
        if kind == :array
          return true unless plain_array?(val) && ::Integer === key && key >= 0 && key < val.length
          val = val[key]
        elsif kind == :hash
          return true unless plain_hash?(val) && val.key?(key)
          val = val[key]
        else
          return true
        end
        return true unless collection?(val)
        return true if OBJ_FROZEN.bind_call(val)
      end
      false
    end

    def hash_key_info(key)
      if plain_string?(key)
        if valid_utf8_string?(key)
          norm = normalize_text(key)
          [norm.empty? ? '""' : norm, norm, true]
        else
          [UNSUPPORTED_HASH_KEY_LABEL, UNSUPPORTED_HASH_KEY_LABEL, false]
        end
      elsif ::Symbol === key
        raw = safe_utf8(key.to_s)
        [":#{raw}", raw, true]
      elsif safe_int?(key)
        text = key.to_s
        [text, text, true]
      else
        [UNSUPPORTED_HASH_KEY_LABEL, UNSUPPORTED_HASH_KEY_LABEL, false]
      end
    end

    def variable_scope_entries(category, query, offset, limit)
      scope_id = category.sub(/\Avariables:/, "")
      parent = path_for_var(scope_id)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") if parent[:steps].length >= MAX_VAR_DEPTH
      root_val = $game_variables[parent[:root]]
      container = read_var_path(root_val, parent[:steps])
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless collection?(container)
      frozen = path_ancestor_frozen?(root_val, parent[:steps])
      rows = []
      if plain_array?(container)
        indices = (0...container.length).select do |idx|
          query.empty? || idx.to_s.include?(query) || "[#{idx}]".include?(query)
        end
        indices[offset, limit].to_a.each do |idx|
          label = "[#{idx}]"
          steps = parent[:steps] + [[:array, idx]]
          id = register_var_path(parent[:root], steps, category, label)
          rows << describe_variable(id, label, container[idx], steps.length, read_only: frozen)
        end
        page = page_items(rows, 0, limit, "entries")
        next_off = offset + page["entries"].length
        { "entries" => page["entries"], "nextOffset" => next_off < indices.length ? next_off : nil }
      else
        entries = []
        raw_idx = 0
        container.each do |k, v|
          lbl, search_text, supported_key = hash_key_info(k)
          display_lbl = make_label(lbl, UNSUPPORTED_HASH_KEY_LABEL, 160)
          if query.empty? || display_lbl.downcase.include?(query) || search_text.downcase.include?(query)
            entries << [k, v, display_lbl, supported_key, raw_idx]
          end
          raw_idx += 1
        end
        entries[offset, limit].to_a.each do |k, v, display_lbl, supported_key, idx|
          if supported_key
            steps = parent[:steps] + [[:hash, k]]
            id = register_var_path(parent[:root], steps, category, display_lbl)
            rows << describe_variable(id, display_lbl, v, steps.length, read_only: frozen)
          else
            id = "#{parent[:root]}:u#{idx}"
            rows << describe_variable(id, display_lbl, nil, parent[:steps].length + 1, read_only: true, unsupported_key: true)
          end
        end
        page = page_items(rows, 0, limit, "entries")
        next_off = offset + page["entries"].length
        { "entries" => page["entries"], "nextOffset" => next_off < entries.length ? next_off : nil }
      end
    end

    def set_variable(category, id, value)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless $game_variables.respond_to?(:[]=)
      path = path_for_var(id)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless path[:category] == category
      root_val = $game_variables[path[:root]]
      current = read_var_path(root_val, path[:steps])
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless valid_variable_write?(current, value)
      write_val = plain_string?(current) ? encode_variable_string(current, value) : value
      replacement = replace_var_path(root_val, path[:steps], write_val)
      $game_variables[path[:root]] = replacement
      mark_map_refresh
      actual = read_var_path($game_variables[path[:root]], path[:steps])
      label = path[:label]
      if category == "variables"
        names = variable_names
        raw = safe_utf8(names[path[:root]].to_s).strip
        label = raw.empty? ? "变量 #{path[:root]}" : raw
      end
      { "entry" => describe_variable(id, label, actual, path[:steps].length) }
    end

    # --- Switches ---

    def switch_rows
      names = $data_system.respond_to?(:switches) ? $data_system.switches : nil
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless names.is_a?(Array) && $game_switches.respond_to?(:[])
      named = []
      unnamed = []
      (1...names.length).each do |id|
        raw = safe_utf8(names[id].to_s).strip
        label = raw.empty? ? "开关 #{id}" : raw
        row = entry_hash(id.to_s, label, !!$game_switches[id])
        (raw.empty? ? unnamed : named) << row
      end
      named + unnamed
    end

    # --- Actors ---

    def actor_max_level(actor, actor_id)
      if actor.respond_to?(:max_level)
        v = actor.max_level
        return v if safe_int?(v) && v >= 1
      end
      if $data_actors.is_a?(Array) && (data = $data_actors[actor_id])
        if data.respond_to?(:final_level) && safe_int?(data.final_level) && data.final_level >= 1
          return data.final_level
        end
        if data.respond_to?(:max_level) && safe_int?(data.max_level) && data.max_level >= 1
          return data.max_level
        end
      end
      99
    end

    def actor_fields_for(actor, actor_id)
      if @rgss_ver == 1
        maxhp = actor.respond_to?(:maxhp) && safe_int?(actor.maxhp) ? [actor.maxhp, 0].max : 9999
        maxsp = actor.respond_to?(:maxsp) && safe_int?(actor.maxsp) ? [actor.maxsp, 0].max : 9999
        maxhp_lim = actor.respond_to?(:maxhp_limit) && safe_int?(actor.maxhp_limit) ? [actor.maxhp_limit, 1].max : 9_999
        [
          ["hp", "生命", :hp, :hp=, 0, maxhp],
          ["sp", "魔法", :sp, :sp=, 0, maxsp],
          ["level", "等级", :level, :level=, 1, actor_max_level(actor, actor_id)],
          ["exp", "经验", :exp, :exp=, 0, 9_999_999],
          ["maxhp", "最大生命", :maxhp, :maxhp=, 1, maxhp_lim],
          ["maxsp", "最大魔法", :maxsp, :maxsp=, 0, 9_999],
          ["str", "力量", :str, :str=, 1, 999],
          ["dex", "灵巧", :dex, :dex=, 1, 999],
          ["agi", "敏捷", :agi, :agi=, 1, 999],
          ["int", "魔力", :int, :int=, 1, 999]
        ].select { |_, _, g, s, _, _| actor.respond_to?(g) && actor.respond_to?(s) }
      elsif @rgss_ver == 2
        maxhp = actor.respond_to?(:maxhp) && safe_int?(actor.maxhp) ? [actor.maxhp, 0].max : 9999
        maxmp = actor.respond_to?(:maxmp) && safe_int?(actor.maxmp) ? [actor.maxmp, 0].max : 9999
        maxhp_lim = actor.respond_to?(:maxhp_limit) && safe_int?(actor.maxhp_limit) ? [actor.maxhp_limit, 1].max : 9_999
        level_setter = actor.respond_to?(:change_level) ? :change_level : :level=
        exp_setter = actor.respond_to?(:change_exp) ? :change_exp : :exp=
        [
          ["hp", "生命", :hp, :hp=, 0, maxhp],
          ["mp", "魔法", :mp, :mp=, 0, maxmp],
          ["level", "等级", :level, level_setter, 1, actor_max_level(actor, actor_id)],
          ["exp", "经验", :exp, exp_setter, 0, 9_999_999],
          ["maxhp", "最大生命", :maxhp, :maxhp=, 1, maxhp_lim],
          ["maxmp", "最大魔法", :maxmp, :maxmp=, 0, 9_999],
          ["atk", "攻击", :atk, :atk=, 1, 999],
          ["def", "防御", :def, :def=, 1, 999],
          ["spi", "精神", :spi, :spi=, 1, 999],
          ["agi", "敏捷", :agi, :agi=, 1, 999]
        ].select { |_, _, g, s, _, _| actor.respond_to?(g) && actor.respond_to?(s) }
      else
        mhp = actor.respond_to?(:mhp) && safe_int?(actor.mhp) ? [actor.mhp, 0].max : 9999
        mmp = actor.respond_to?(:mmp) && safe_int?(actor.mmp) ? [actor.mmp, 0].max : 9999
        max_tp = actor.respond_to?(:max_tp) && safe_int?(actor.max_tp) ? [actor.max_tp, 0].max : 100
        base = [
          ["hp", "生命", :hp, :hp=, 0, mhp],
          ["mp", "魔法", :mp, :mp=, 0, mmp],
          ["tp", "TP", :tp, :tp=, 0, max_tp],
          ["level", "等级", :level, :change_level, 1, actor_max_level(actor, actor_id)],
          ["exp", "经验", :exp, :change_exp, 0, 999_999_999]
        ].select { |_, _, g, s, _, _| actor.respond_to?(g) && actor.respond_to?(s) }
        if actor.respond_to?(:param) && actor.respond_to?(:add_param)
          [
            ["mhp", "最大生命", 0], ["mmp", "最大魔法", 1], ["atk", "攻击", 2],
            ["def", "防御", 3], ["mat", "魔法攻击", 4], ["mdf", "魔法防御", 5],
            ["agi", "敏捷", 6], ["luk", "幸运", 7]
          ].each do |key, label, pid|
            pmin = actor.respond_to?(:param_min) && safe_int?(actor.param_min(pid)) ? actor.param_min(pid) : (pid == 1 ? 0 : 1)
            pmax = actor.respond_to?(:param_max) && safe_int?(actor.param_max(pid)) ? actor.param_max(pid) : 999_999
            pmax = pmin if pmax < pmin
            base << [key, label, [:param, pid], [:add_param, pid], pmin, pmax]
          end
        end
        base
      end
    end

    def read_actor_field(actor, getter)
      val =
        if getter.is_a?(Array) && getter[0] == :param
          actor.param(getter[1])
        else
          actor.public_send(getter)
        end
      val = val.to_i if val.is_a?(Float) && val.finite?
      val
    end

    def write_actor_field(actor, setter, value)
      if setter.is_a?(Array) && setter[0] == :add_param
        pid = setter[1]
        actor.add_param(pid, value - actor.param(pid))
      elsif setter == :change_level || setter == :change_exp
        actor.public_send(setter, value, false)
      else
        actor.public_send(setter, value)
      end
    end

    def actor_rows(selected_actor_id = nil)
      members = party_members(all: false)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless members
      rows = []
      seen = {}
      members.each do |actor|
        id = actor_id_of(actor)
        next unless id && !seen[id]
        seen[id] = true
        next if selected_actor_id && id != selected_actor_id
        name = actor_name_of(actor, id)
        actor_fields_for(actor, id).each do |key, field_label, getter, _setter, min_val, max_val|
          val = read_actor_field(actor, getter)
          display = selected_actor_id.nil? ? "#{name} · #{field_label}" : field_label
          upper = [max_val, min_val].max
          if safe_int?(val) && !%w[hp sp mp tp level].include?(key) && val > upper
            upper = val
          end
          rows << entry_hash("#{id}:#{key}", display, val, min_val, upper)
        end
      end
      rows
    end

    # --- Skills / States / Classes ---

    def rows_for_actors(source, selected_actor_id, category)
      members = party_members(all: false)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless members && source.is_a?(Array)
      rows = []
      seen = {}
      members.each do |actor|
        id = actor_id_of(actor)
        next unless id && !seen[id] && actor_supports_category?(actor, category)
        seen[id] = true
        next if selected_actor_id && id != selected_actor_id
        name = actor_name_of(actor, id)
        yield(actor, id, name, rows)
      end
      rows
    end

    def skill_learned?(actor, skill)
      if @rgss_ver == 1
        !!actor.skill_learn?(skill.id)
      else
        !!actor.skill_learn?(skill)
      end
    end

    def skill_rows(selected_actor_id = nil)
      source = $data_skills
      rows_for_actors(source, selected_actor_id, "skills") do |actor, actor_id, actor_name, rows|
        (1...source.length).each do |idx|
          skill = source[idx]
          next unless skill && skill.respond_to?(:id) && skill.id == idx
          sname = skill.respond_to?(:name) ? safe_utf8(skill.name.to_s).strip : ""
          next if sname.empty?
          display = selected_actor_id.nil? ? "#{actor_name} · #{sname}" : sname
          rows << entry_hash("#{actor_id}:#{skill.id}", display, skill_learned?(actor, skill))
        end
      end
    end

    def death_state?(actor, state)
      if @rgss_ver == 1
        return true if state.respond_to?(:zero_hp) && state.zero_hp
        state.id == 1 && !state.respond_to?(:zero_hp)
      elsif @rgss_ver == 2
        state.id == 1
      else
        death_id = actor.respond_to?(:death_state_id) ? actor.death_state_id : 1
        state.id == death_id
      end
    end

    def state_rows(selected_actor_id = nil)
      source = $data_states
      rows_for_actors(source, selected_actor_id, "states") do |actor, actor_id, actor_name, rows|
        (1...source.length).each do |idx|
          state = source[idx]
          next unless state && state.respond_to?(:id) && state.id == idx
          next if death_state?(actor, state)
          sname = make_label(state.respond_to?(:name) ? state.name : "", "状态 #{state.id}", 160)
          display = selected_actor_id.nil? ? "#{actor_name} · #{sname}" : sname
          rows << entry_hash("#{actor_id}:#{state.id}", display, !!actor.state?(state.id))
        end
      end
    end

    def class_rows(selected_actor_id = nil)
      source = $data_classes
      rows_for_actors(source, selected_actor_id, "classes") do |actor, actor_id, actor_name, rows|
        current_id = actor.class_id
        (1...source.length).each do |idx|
          cls = source[idx]
          next unless cls && cls.respond_to?(:id) && cls.id == idx
          cname = make_label(cls.respond_to?(:name) ? cls.name : "", "职业 #{cls.id}", 160)
          display = selected_actor_id.nil? ? "#{actor_name} · #{cname}" : cname
          rows << entry_hash("#{actor_id}:#{cls.id}", display, cls.id == current_id)
        end
      end
    end

    # --- Party ---

    def party_rows
      source = $data_actors
      members = party_members(all: true)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless source.is_a?(Array) && members
      positions = {}
      member_by_id = {}
      members.each_with_index do |actor, idx|
        aid = actor_id_of(actor)
        next unless aid && !positions.key?(aid)
        positions[aid] = idx + 1
        member_by_id[aid] = actor
      end
      in_party = []
      out_party = []
      (1...source.length).each do |idx|
        data = source[idx]
        next unless data && data.respond_to?(:id) && data.id == idx
        pos = positions[data.id] || 0
        member = member_by_id[data.id]
        raw_name = member && member.respond_to?(:name) ? member.name : (data.respond_to?(:name) ? data.name : "")
        name = make_label(raw_name, "角色 #{data.id}", 160)
        max_pos = pos > 0 ? members.length : members.length + 1
        row = entry_hash(data.id.to_s, name, pos, 0, max_pos)
        if pos > 0
          in_party << [pos, row]
        else
          out_party << row
        end
      end
      in_party.sort_by(&:first).map(&:last) + out_party
    end

    def swap_party_order(pos_a, pos_b)
      party = $game_party
      if party.respond_to?(:swap_order)
        party.swap_order(pos_a, pos_b)
        return true
      end
      raw = party.instance_variable_get(:@actors)
      members = party_members(all: true)
      if raw.is_a?(Array) && members && raw.length == members.length &&
         pos_a >= 0 && pos_b >= 0 && pos_a < raw.length && pos_b < raw.length
        raw[pos_a], raw[pos_b] = raw[pos_b], raw[pos_a]
        $game_player.refresh if $game_player && $game_player.respond_to?(:refresh)
        return true
      end
      false
    end

    # --- Dispatch Entries & Set ---

    def resolve_category(category)
      if (m = /\A(actors|skills|states|classes):([1-9]\d*)\z/.match(category))
        base = m[1]
        actor_id = m[2].to_i
        valid = party_groups(base).any? { |g| g["id"] == category }
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless valid
        return [base, actor_id]
      end
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless CATEGORY_IDS.include?(category) && category != "self_switches"
      [category, nil]
    end

    def rows_for_category(category)
      require_ready!
      base, selected_actor_id = resolve_category(category)
      case base
      when "gold"
        [entry_hash("gold", "金币", $game_party.gold, 0, gold_max)]
      when "items", "weapons", "armors"
        inventory_rows(base)
      when "variables"
        variable_root_rows
      when "switches"
        switch_rows
      when "actors"
        actor_rows(selected_actor_id)
      when "skills"
        skill_rows(selected_actor_id)
      when "states"
        state_rows(selected_actor_id)
      when "classes"
        class_rows(selected_actor_id)
      when "party"
        party_rows
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
    end

    def list_entries(body)
      category = body["category"]
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless category.is_a?(String) && category =~ TOKEN_RE
      query, offset, limit = validate_page_args(body)
      require_ready!
      if category.start_with?("variables:")
        return variable_scope_entries(category, query, offset, limit)
      end
      rows = rows_for_category(category).select do |row|
        query.empty? || row["id"].downcase.include?(query) || row["label"].downcase.include?(query)
      end
      page_items(rows, offset, limit, "entries")
    end

    def set_entry(body)
      category = body["category"]
      id = body["id"]
      value = body["value"]
      unless category.is_a?(String) && category =~ TOKEN_RE && id.is_a?(String) && id =~ TOKEN_RE
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
      require_ready!
      if category == "variables" || category.start_with?("variables:")
        return set_variable(category, id, value)
      end
      entry = rows_for_category(category).find { |row| row["id"] == id }
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless entry && entry["valueType"] != "unsupported"
      case entry["valueType"]
      when "number"
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless safe_int?(value) &&
          (entry["min"].nil? || value >= entry["min"]) && (entry["max"].nil? || value <= entry["max"])
      when "boolean"
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless plain_bool?(value)
      when "text"
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless valid_utf8_string?(value)
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
      base, _selected = resolve_category(category)
      apply_set(base, id, value)
      updated = rows_for_category(category).find { |row| row["id"] == id }
      if !updated || (%w[states classes party].include?(base) && updated["value"] != value)
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
      end
      { "entry" => updated }
    end

    def find_party_actor(actor_id)
      members = party_members(all: false)
      return nil unless members
      members.find { |a| actor_id_of(a) == actor_id }
    end

    def apply_set(base, id, value)
      case base
      when "gold"
        $game_party.gain_gold(value - $game_party.gold)
      when "items", "weapons", "armors"
        source = item_source(base)
        item = source[id.to_i]
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless item
        set_item_count(base, item, value)
        mark_map_refresh
      when "switches"
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless $game_switches.respond_to?(:[]=)
        $game_switches[id.to_i] = value
        mark_map_refresh
      when "skills"
        actor_id, skill_id = id.split(":").map(&:to_i)
        actor = find_party_actor(actor_id)
        unless actor && actor.respond_to?(:learn_skill) && actor.respond_to?(:forget_skill)
          raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
        end
        value ? actor.learn_skill(skill_id) : actor.forget_skill(skill_id)
      when "states"
        actor_id, state_id = id.split(":").map(&:to_i)
        actor = find_party_actor(actor_id)
        unless actor && actor.respond_to?(:add_state) && actor.respond_to?(:remove_state)
          raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
        end
        value ? actor.add_state(state_id) : actor.remove_state(state_id)
      when "classes"
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless value == true
        actor_id, class_id = id.split(":").map(&:to_i)
        actor = find_party_actor(actor_id)
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless actor
        if actor.respond_to?(:change_class)
          arity = actor.method(:change_class).arity
          if arity == 1
            actor.change_class(class_id)
          else
            actor.change_class(class_id, true)
          end
        elsif actor.respond_to?(:class_id=)
          actor.class_id = class_id
        else
          raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
        end
      when "party"
        actor_id = id.to_i
        members = party_members(all: true)
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless members
        position = members.index { |a| actor_id_of(a) == actor_id }
        if position.nil? && value == members.length + 1 && $game_party.respond_to?(:add_actor)
          $game_party.add_actor(actor_id)
        elsif position && value == 0 && members.length > 1 && $game_party.respond_to?(:remove_actor)
          $game_party.remove_actor(actor_id)
        elsif position && value >= 1 && (value - (position + 1)).abs == 1
          raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless swap_party_order(position, value - 1)
        else
          raise EditorError.new("RPG_GAME_EDITOR_INVALID")
        end
        mark_map_refresh
      when "actors"
        actor_id_str, field_key = id.split(":", 2)
        actor_id = actor_id_str.to_i
        actor = find_party_actor(actor_id)
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless actor
        spec = actor_fields_for(actor, actor_id).find { |k, *| k == field_key }
        raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless spec
        write_actor_field(actor, spec[3], value)
      else
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
    end

    # --- Event Self Switches ---

    def map_infos
      if defined?($data_mapinfos) && $data_mapinfos.is_a?(Hash)
        return $data_mapinfos
      end
      return @map_infos_cache if @map_infos_cache.is_a?(Hash)
      loaded = Kernel.load_data("Data/MapInfos.#{data_ext}")
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless loaded.is_a?(Hash)
      @map_infos_cache = loaded
    rescue EditorError
      raise
    rescue Exception
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
    end

    def map_info_for(map_id)
      return nil unless map_id.is_a?(Integer) && map_id > 0
      infos = map_infos
      infos[map_id]
    end

    def map_label(map_id, info)
      raw = info && info.respond_to?(:name) ? info.name : ""
      make_label(raw, "地图 #{map_id}", 160)
    end

    def list_maps(body)
      require_ready!
      query, offset, limit = validate_page_args(body)
      current_id = $game_map.map_id
      current_info = map_info_for(current_id)
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless current_info
      infos = map_infos
      maps = infos.keys.select { |k| k.is_a?(Integer) && k > 0 && infos[k] }.sort.map do |mid|
        { "id" => mid, "label" => map_label(mid, infos[mid]) }
      end.select do |m|
        query.empty? || m["label"].downcase.include?(query) || m["id"].to_s.include?(query)
      end
      page = page_items(maps, offset, limit, "maps")
      {
        "currentMapId" => current_id,
        "currentMapName" => map_label(current_id, current_info),
        "maps" => page["maps"],
        "nextOffset" => page["nextOffset"]
      }
    end

    def load_map_data(map_id)
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless map_info_for(map_id)
      if $game_map.map_id == map_id
        current = $game_map.instance_variable_get(:@map)
        return current if current && current.respond_to?(:events) && current.events.is_a?(Hash)
      end
      return @map_cache[map_id] if @map_cache.key?(map_id)
      data = Kernel.load_data(sprintf("Data/Map%03d.%s", map_id, data_ext))
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE") unless data && data.respond_to?(:events) && data.events.is_a?(Hash)
      if @map_cache_order.length >= MAX_MAP_CACHE
        evicted = @map_cache_order.shift
        @map_cache.delete(evicted)
      end
      @map_cache[map_id] = data
      @map_cache_order << map_id
      data
    rescue EditorError
      raise
    rescue Exception
      raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
    end

    def page_summary(page)
      raw_list = page.respond_to?(:list) && page.list.is_a?(Array) ? page.list : []
      commands = raw_list.select { |c| c && c.respond_to?(:code) && c.code.is_a?(Integer) && c.code > 0 }
      text_codes = @rgss_ver == 1 ? [101, 401] : [401, 405]
      commands.each do |cmd|
        next unless text_codes.include?(cmd.code)
        params = cmd.respond_to?(:parameters) ? cmd.parameters : nil
        next unless params.is_a?(Array) && params[0].is_a?(String)
        text = safe_utf8(params[0]).gsub(/\s+/, " ").strip
        return "首句：#{truncate_utf16(text, 100)}" unless text.empty?
      end
      graphic = page.respond_to?(:graphic) ? page.graphic : nil
      has_image = !!(graphic && (
        (graphic.respond_to?(:tile_id) && graphic.tile_id.is_a?(Integer) && graphic.tile_id > 0) ||
        (graphic.respond_to?(:character_name) && !safe_utf8(graphic.character_name.to_s).empty?)
      ))
      if commands.empty?
        has_image ? "有图像，无事件指令" : "无图像、无事件指令"
      else
        has_image ? "有图像和事件指令" : "无图像，有事件指令"
      end
    end

    def event_row(map_id, id, event)
      switches = {}
      SELF_SWITCH_KEYS.each do |key|
        switches[key] = !!$game_self_switches[[map_id, id, key]]
      end
      pages = event.respond_to?(:pages) && event.pages.is_a?(Array) ? event.pages : []
      page_uses = []
      pages.each_with_index do |page, idx|
        cond = page && page.respond_to?(:condition) ? page.condition : nil
        next unless cond && cond.respond_to?(:self_switch_valid) && cond.self_switch_valid
        ch = cond.respond_to?(:self_switch_ch) ? safe_utf8(cond.self_switch_ch.to_s) : ""
        next unless SELF_SWITCH_KEYS.include?(ch)
        page_uses << { "key" => ch, "page" => idx + 1, "summary" => page_summary(page) }
        break if page_uses.length >= 200
      end
      {
        "id" => id,
        "label" => make_label(event.respond_to?(:name) ? event.name : "", "事件 #{id}", 160),
        "x" => event.respond_to?(:x) && safe_int?(event.x) ? event.x : 0,
        "y" => event.respond_to?(:y) && safe_int?(event.y) ? event.y : 0,
        "switches" => switches,
        "pageUses" => page_uses
      }
    end

    def event_rows(map_id)
      unless $game_self_switches && $game_self_switches.respond_to?(:[])
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
      end
      data = load_map_data(map_id)
      rows = []
      data.events.keys.select { |k| k.is_a?(Integer) && k > 0 }.sort.each do |id|
        ev = data.events[id]
        next unless ev
        row = event_row(map_id, id, ev)
        rows << row unless row["pageUses"].empty?
      end
      rows
    end

    def list_events(body)
      require_ready!
      map_id = body["mapId"]
      raise EditorError.new("RPG_GAME_EDITOR_INVALID") unless map_info_for(map_id)
      query, offset, limit = validate_page_args(body)
      rows = event_rows(map_id).select do |ev|
        query.empty? || ev["label"].downcase.include?(query) || ev["id"].to_s.include?(query)
      end
      page_items(rows, offset, limit, "events")
    end

    def set_self_switch(body)
      require_ready!
      map_id = body["mapId"]
      event_id = body["eventId"]
      key = body["key"]
      value = body["value"]
      unless map_info_for(map_id) && event_id.is_a?(Integer) && event_id > 0 &&
             SELF_SWITCH_KEYS.include?(key) && plain_bool?(value) &&
             $game_self_switches && $game_self_switches.respond_to?(:[]=)
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
      row = event_rows(map_id).find { |ev| ev["id"] == event_id }
      unless row && row["pageUses"].any? { |u| u["key"] == key }
        raise EditorError.new("RPG_GAME_EDITOR_INVALID")
      end
      $game_self_switches[[map_id, event_id, key]] = value
      mark_map_refresh
      actual = event_rows(map_id).find { |ev| ev["id"] == event_id }
      unless actual && actual["switches"][key] == value
        raise EditorError.new("RPG_GAME_EDITOR_UNAVAILABLE")
      end
      { "event" => actual }
    end
  end
end

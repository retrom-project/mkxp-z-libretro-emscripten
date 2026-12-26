# Retrom embedded RGSS1/2/3 custom translation runtime hooks.
# Loaded before game Scripts execute whenever RetromTextHook.active? is true.

module ::RetromTextHook
  module Runtime
    DATA_FILE_RE = /(?:^|[\/\\])data[\/\\](.+)\.(?:rxdata|rvdata|rvdata2)\z/i
    SKIP_BASENAME_RE = /\A(?:scripts|save)/i
    ACTOR_ESCAPE_RE = /(?<!\\)\\N\[(\d+)\]/i
    PARTY_ESCAPE_RE = /(?<!\\)\\P\[(\d+)\]/i

    SYSTEM_WORDS_FIELDS = [
      :gold, :hp, :sp, :str, :dex, :agi, :int, :atk, :pdef, :mdef,
      :weapon, :armor1, :armor2, :armor3, :armor4,
      :attack, :skill, :guard, :item, :equip
    ].freeze

    SYSTEM_TERMS_SCALAR_FIELDS = [
      :level, :level_a, :hp, :hp_a, :mp, :mp_a, :atk, :def, :spi, :agi,
      :weapon, :armor1, :armor2, :armor3, :armor4, :weapon1, :weapon2,
      :attack, :skill, :guard, :item, :equip, :status, :save, :game_end,
      :fight, :escape, :new_game, :continue, :shutdown, :to_title, :cancel, :gold
    ].freeze

    SYSTEM_TERMS_ARRAY_FIELDS = [:basic, :params, :etypes, :commands].freeze
    SYSTEM_ARRAY_FIELDS = [:elements, :skill_types, :weapon_types, :armor_types, :equip_types].freeze

    @draw_text_ex_depth = 0
    @convert_escape_depth = 0
    @hooked_classes = {}
    @all_hooked = false

    class << self
      def rgss_version
        if ::RetromTextHook.respond_to?(:rgss_version)
          ::RetromTextHook.rgss_version
        elsif defined?(::RGSS_VERSION)
          3
        else
          1
        end
      end

      def in_draw_text_ex?
        @draw_text_ex_depth > 0
      end

      def with_draw_text_ex
        @draw_text_ex_depth += 1
        begin
          yield
        ensure
          @draw_text_ex_depth -= 1
        end
      end

      def in_convert_escape?
        @convert_escape_depth > 0
      end

      def with_convert_escape
        @convert_escape_depth += 1
        begin
          yield
        ensure
          @convert_escape_depth -= 1
        end
      end

      # RGSS1/RGSS2 strings are ASCII-8BIT containing UTF-8 bytes, so String#length
      # counts bytes rather than characters. Count UTF-8 characters accurately so
      # single-character typing in Window_Message is always skipped cleanly.
      def single_char?(str)
        return true unless str.is_a?(String)
        return true if str.bytesize <= 1
        if str.encoding == Encoding::ASCII_8BIT
          copy = str.dup.force_encoding(Encoding::UTF_8)
          return copy.valid_encoding? ? copy.length <= 1 : str.bytesize <= 1
        end
        str.length <= 1
      rescue Exception
        false
      end

      def match_encoding(str, enc)
        return str unless str.is_a?(String)
        return str if str.encoding == enc
        if enc == Encoding::ASCII_8BIT
          str.dup.force_encoding(Encoding::ASCII_8BIT)
        elsif enc == Encoding::UTF_8
          if str.encoding == Encoding::ASCII_8BIT
            copy = str.dup.force_encoding(Encoding::UTF_8)
            copy.valid_encoding? ? copy : str
          else
            str.encode(Encoding::UTF_8)
          end
        else
          str
        end
      rescue Exception
        str
      end

      def translate_str(str, file = nil, id = nil, speaker = false)
        return str unless str.is_a?(String) && !str.empty? && ::RetromTextHook.active?
        if speaker
          if file && id
            probe = match_encoding("", str.encoding)
            by_id_out = ::RetromTextHook.translate_id(file, id, probe)
            return by_id_out if by_id_out.is_a?(String) && !by_id_out.empty? && !by_id_out.equal?(probe)
          end
          out = ::RetromTextHook.translate_speaker(str)
          return out unless out.equal?(str)
          return ::RetromTextHook.translate(str)
        end
        if file && id
          return ::RetromTextHook.translate_id(file, id, str)
        end
        ::RetromTextHook.translate(str)
      rescue Exception
        str
      end

      def translate_bitmap_text(str)
        return str unless str.is_a?(String) && !str.empty? && ::RetromTextHook.active?
        return str if in_draw_text_ex? || single_char?(str)
        ::RetromTextHook.translate(str)
      rescue Exception
        str
      end

      def translate_field!(obj, getter, setter, file = nil, id = nil, speaker = false)
        return unless obj.respond_to?(getter) && obj.respond_to?(setter)
        val = obj.public_send(getter)
        return unless val.is_a?(String) && !val.empty?
        out = translate_str(val, file, id, speaker)
        obj.public_send(setter, out) unless out.equal?(val)
      rescue Exception
        nil
      end

      def translate_string_array!(arr, file = nil, prefix = nil)
        return unless arr.is_a?(Array)
        i = 0
        len = arr.length
        while i < len
          val = arr[i]
          if val.is_a?(String) && !val.empty?
            id = prefix ? "#{prefix}:#{i}" : nil
            out = translate_str(val, file, id, false)
            arr[i] = out unless out.equal?(val)
          end
          i += 1
        end
      rescue Exception
        nil
      end

      def normalize_data_filename(filename)
        return nil unless filename.is_a?(String)
        raw = filename.encoding == Encoding::ASCII_8BIT ? filename.dup.force_encoding(Encoding::UTF_8) : filename
        return nil unless raw.valid_encoding?
        match = DATA_FILE_RE.match(raw)
        return nil unless match
        rel = match[1].tr("\\", "/")
        base = rel.split("/").last.to_s
        return nil if base.empty? || SKIP_BASENAME_RE.match?(base)
        "Data/#{rel}#{raw[raw.rindex('.')..-1]}"
      rescue Exception
        nil
      end

      def translate_system!(sys, file)
        translate_field!(sys, :game_title, :game_title=, file, "game_title")
        translate_field!(sys, :currency_unit, :currency_unit=, file, "currency_unit")
        SYSTEM_ARRAY_FIELDS.each do |field|
          if sys.respond_to?(field)
            translate_string_array!(sys.public_send(field), file, field.to_s)
          end
        end
        if sys.respond_to?(:words)
          words = sys.words
          if words
            SYSTEM_WORDS_FIELDS.each do |field|
              translate_field!(words, field, :"#{field}=", file, "words:#{field}")
            end
          end
        end
        if sys.respond_to?(:terms)
          terms = sys.terms
          if terms
            SYSTEM_TERMS_SCALAR_FIELDS.each do |field|
              if terms.respond_to?(field) && terms.respond_to?(:"#{field}=")
                val = terms.public_send(field)
                translate_field!(terms, field, :"#{field}=", file, "terms:#{field}") if val.is_a?(String)
              end
            end
            SYSTEM_TERMS_ARRAY_FIELDS.each do |field|
              if terms.respond_to?(field)
                val = terms.public_send(field)
                translate_string_array!(val, file, "terms:#{field}") if val.is_a?(Array)
              end
            end
          end
        end
      end

      def make_event_command(proto_cmd, code, indent, params)
        if defined?(::RPG::EventCommand)
          ::RPG::EventCommand.new(code, indent, params)
        else
          copy = proto_cmd.dup
          copy.code = code if copy.respond_to?(:code=)
          copy.indent = indent if copy.respond_to?(:indent=)
          copy.parameters = params if copy.respond_to?(:parameters=)
          copy
        end
      end

      def join_lines_preserving_encoding(lines)
        enc = lines[0].encoding
        sep = match_encoding("\n", enc)
        out = "".dup
        out.force_encoding(enc) if enc == Encoding::ASCII_8BIT || enc == Encoding::UTF_8
        i = 0
        len = lines.length
        while i < len
          out << sep if i > 0
          out << match_encoding(lines[i], enc)
          i += 1
        end
        out
      end

      def translate_event_list!(list, file, scope)
        return unless list.is_a?(Array) && !list.empty?
        ver = rgss_version
        new_list = []
        mutated = false
        i = 0
        len = list.length

        while i < len
          cmd = list[i]
          code = cmd.respond_to?(:code) ? cmd.code : nil
          params = cmd.respond_to?(:parameters) ? cmd.parameters : nil
          indent = cmd.respond_to?(:indent) ? cmd.indent : 0

          if ver == 1 && code == 101 && params.is_a?(Array) && params[0].is_a?(String)
            # RPG Maker XP: 101 carries line 0, followed by contiguous 401 continuation lines.
            start_idx = i
            lines = [params[0]]
            orig_enc = params[0].encoding
            orig_cmds = [cmd]
            j = i + 1
            while j < len
              nc = list[j]
              nc_code = nc.respond_to?(:code) ? nc.code : nil
              nc_params = nc.respond_to?(:parameters) ? nc.parameters : nil
              break unless nc_code == 401 && nc_params.is_a?(Array) && nc_params[0].is_a?(String)
              lines << nc_params[0]
              orig_cmds << nc
              j += 1
            end
            block = join_lines_preserving_encoding(lines)
            translated = translate_str(block, file, "#{scope}:#{start_idx}", false)
            if !translated.equal?(block) && translated != block
              tlines = translated.split("\n", -1).map { |l| match_encoding(l, orig_enc) }
              tlines = [match_encoding("", orig_enc)] if tlines.empty?
              mutated = true
              paginate = (orig_cmds.length <= 4 && tlines.length > 4)
              k = 0
              tlen = tlines.length
              while k < tlen
                c_code = (k == 0 || (paginate && (k % 4) == 0)) ? 101 : 401
                if k < orig_cmds.length && orig_cmds[k].code == c_code
                  orig_cmds[k].parameters[0] = tlines[k]
                  new_list << orig_cmds[k]
                else
                  new_list << make_event_command(cmd, c_code, indent, [tlines[k]])
                end
                k += 1
              end
            else
              orig_cmds.each { |c| new_list << c }
            end
            i = j
            next
          elsif ver >= 2 && code == 401 && params.is_a?(Array) && params[0].is_a?(String)
            # RPG Maker VX / VX Ace: NEVER touch 101 (face graphic filename!).
            # Only merge and translate contiguous 401 text lines.
            start_idx = i
            lines = [params[0]]
            orig_enc = params[0].encoding
            orig_cmds = [cmd]
            j = i + 1
            while j < len
              nc = list[j]
              nc_code = nc.respond_to?(:code) ? nc.code : nil
              nc_params = nc.respond_to?(:parameters) ? nc.parameters : nil
              break unless nc_code == 401 && nc_params.is_a?(Array) && nc_params[0].is_a?(String)
              lines << nc_params[0]
              orig_cmds << nc
              j += 1
            end
            block = join_lines_preserving_encoding(lines)
            translated = translate_str(block, file, "#{scope}:#{start_idx}", false)
            if !translated.equal?(block) && translated != block
              tlines = translated.split("\n", -1).map { |l| match_encoding(l, orig_enc) }
              tlines = [match_encoding("", orig_enc)] if tlines.empty?
              mutated = true
              k = 0
              tlen = tlines.length
              while k < tlen
                if k < orig_cmds.length
                  orig_cmds[k].parameters[0] = tlines[k]
                  new_list << orig_cmds[k]
                else
                  new_list << make_event_command(cmd, 401, indent, [tlines[k]])
                end
                k += 1
              end
            else
              orig_cmds.each { |c| new_list << c }
            end
            i = j
            next
          elsif code == 405 && params.is_a?(Array) && params[0].is_a?(String)
            # Scroll text lines (contiguous 405).
            start_idx = i
            lines = [params[0]]
            orig_enc = params[0].encoding
            orig_cmds = [cmd]
            j = i + 1
            while j < len
              nc = list[j]
              nc_code = nc.respond_to?(:code) ? nc.code : nil
              nc_params = nc.respond_to?(:parameters) ? nc.parameters : nil
              break unless nc_code == 405 && nc_params.is_a?(Array) && nc_params[0].is_a?(String)
              lines << nc_params[0]
              orig_cmds << nc
              j += 1
            end
            block = join_lines_preserving_encoding(lines)
            translated = translate_str(block, file, "#{scope}:#{start_idx}", false)
            if !translated.equal?(block) && translated != block
              tlines = translated.split("\n", -1).map { |l| match_encoding(l, orig_enc) }
              tlines = [match_encoding("", orig_enc)] if tlines.empty?
              mutated = true
              k = 0
              tlen = tlines.length
              while k < tlen
                if k < orig_cmds.length
                  orig_cmds[k].parameters[0] = tlines[k]
                  new_list << orig_cmds[k]
                else
                  new_list << make_event_command(cmd, 405, indent, [tlines[k]])
                end
                k += 1
              end
            else
              orig_cmds.each { |c| new_list << c }
            end
            i = j
            next
          elsif code == 102 && params.is_a?(Array) && params[0].is_a?(Array)
            # Show Choices: translate choice label strings only.
            choices = params[0]
            ci = 0
            clen = choices.length
            while ci < clen
              ch = choices[ci]
              if ch.is_a?(String) && !ch.empty?
                out = translate_str(ch, file, "#{scope}:#{i}:#{ci}", false)
                choices[ci] = out unless out.equal?(ch)
              end
              ci += 1
            end
            new_list << cmd
          elsif (code == 320 || code == 324) && params.is_a?(Array) && params[1].is_a?(String)
            # Change Actor Name (320) / Change Actor Nickname (324).
            val = params[1]
            if !val.empty?
              out = translate_str(val, file, "#{scope}:#{i}", code == 320)
              params[1] = out unless out.equal?(val)
            end
            new_list << cmd
          else
            # Explicitly skip 101 (VX/VXA face graphic), 108/408 (comments), 355/655 (scripts),
            # and all graphic/audio/control commands.
            new_list << cmd
          end
          i += 1
        end

        list.replace(new_list) if mutated
      rescue Exception
        nil
      end

      def translate_map!(map, file)
        translate_field!(map, :display_name, :display_name=, file, "display_name")
        return unless map.respond_to?(:events)
        events = map.events
        return unless events.is_a?(Hash)
        events.each do |ev_id, ev|
          next unless ev && ev.respond_to?(:pages)
          pages = ev.pages
          next unless pages.is_a?(Array)
          pages.each_with_index do |page, p_idx|
            next unless page && page.respond_to?(:list)
            translate_event_list!(page.list, file, "ev#{ev_id}:p#{p_idx}")
          end
        end
      end

      def translate_item_object!(item, file)
        return unless item
        item_id = item.respond_to?(:id) ? item.id : nil
        id_prefix = item_id ? item_id.to_s : nil

        if defined?(::RPG::Actor) && item.is_a?(::RPG::Actor)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil, true)
          translate_field!(item, :nickname, :nickname=, file, id_prefix ? "#{id_prefix}:nickname" : nil)
          translate_field!(item, :description, :description=, file, id_prefix ? "#{id_prefix}:description" : nil)
        elsif defined?(::RPG::Class) && item.is_a?(::RPG::Class)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
        elsif defined?(::RPG::Skill) && item.is_a?(::RPG::Skill)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
          translate_field!(item, :description, :description=, file, id_prefix ? "#{id_prefix}:description" : nil)
          translate_field!(item, :message1, :message1=, file, id_prefix ? "#{id_prefix}:message1" : nil)
          translate_field!(item, :message2, :message2=, file, id_prefix ? "#{id_prefix}:message2" : nil)
        elsif (defined?(::RPG::Item) && item.is_a?(::RPG::Item)) ||
              (defined?(::RPG::Weapon) && item.is_a?(::RPG::Weapon)) ||
              (defined?(::RPG::Armor) && item.is_a?(::RPG::Armor))
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
          translate_field!(item, :description, :description=, file, id_prefix ? "#{id_prefix}:description" : nil)
        elsif defined?(::RPG::Enemy) && item.is_a?(::RPG::Enemy)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
        elsif defined?(::RPG::State) && item.is_a?(::RPG::State)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
          translate_field!(item, :message1, :message1=, file, id_prefix ? "#{id_prefix}:message1" : nil)
          translate_field!(item, :message2, :message2=, file, id_prefix ? "#{id_prefix}:message2" : nil)
          translate_field!(item, :message3, :message3=, file, id_prefix ? "#{id_prefix}:message3" : nil)
          translate_field!(item, :message4, :message4=, file, id_prefix ? "#{id_prefix}:message4" : nil)
        elsif defined?(::RPG::MapInfo) && item.is_a?(::RPG::MapInfo)
          translate_field!(item, :name, :name=, file, id_prefix ? "#{id_prefix}:name" : nil)
        elsif defined?(::RPG::CommonEvent) && item.is_a?(::RPG::CommonEvent)
          if item.respond_to?(:list)
            translate_event_list!(item.list, file, "ce#{item_id || 0}")
          end
        elsif defined?(::RPG::Troop) && item.is_a?(::RPG::Troop)
          if item.respond_to?(:pages) && item.pages.is_a?(Array)
            item.pages.each_with_index do |page, p_idx|
              next unless page && page.respond_to?(:list)
              translate_event_list!(page.list, file, "tr#{item_id || 0}:p#{p_idx}")
            end
          end
        end
      end

      def translate_loaded_data(filename, obj)
        install_runtime_hooks!
        return obj unless ::RetromTextHook.active? && obj
        file = normalize_data_filename(filename)
        return obj unless file

        if defined?(::RPG::System) && obj.is_a?(::RPG::System)
          translate_system!(obj, file)
        elsif defined?(::RPG::Map) && obj.is_a?(::RPG::Map)
          translate_map!(obj, file)
        elsif obj.is_a?(Array)
          obj.each { |item| translate_item_object!(item, file) if item }
        elsif obj.is_a?(Hash)
          obj.each do |key, item|
            if defined?(::RPG::MapInfo) && item.is_a?(::RPG::MapInfo)
              translate_field!(item, :name, :name=, file, "#{key}:name")
            elsif item
              translate_item_object!(item, file)
            end
          end
        end
        obj
      rescue Exception
        obj
      end

      # Translate actor names referenced via \N[n] and \P[n] for old Japanese saves
      # on engines/scripts that do not route through Window_Base#actor_name.
      def translate_actor_escapes_for_display(text)
        return text unless text.is_a?(String) && !text.empty? && ::RetromTextHook.active?
        return text unless text.include?("\\")
        enc = text.encoding
        out = text
        if defined?($game_actors) && $game_actors
          out = out.gsub(ACTOR_ESCAPE_RE) do |m|
            idx = Regexp.last_match(1).to_i
            actor = $game_actors[idx] rescue nil
            raw = (actor && actor.respond_to?(:name)) ? actor.name : nil
            if raw.is_a?(String) && !raw.empty?
              tr = translate_str(raw, nil, nil, true)
              !tr.equal?(raw) ? match_encoding(tr, enc) : m
            else
              m
            end
          end
        end
        if defined?($game_party) && $game_party
          out = out.gsub(PARTY_ESCAPE_RE) do |m|
            idx = Regexp.last_match(1).to_i
            members =
              if $game_party.respond_to?(:members)
                $game_party.members
              elsif $game_party.respond_to?(:actors)
                $game_party.actors
              end
            actor = (members.is_a?(Array) && idx >= 1) ? members[idx - 1] : nil
            raw = (actor && actor.respond_to?(:name)) ? actor.name : nil
            if raw.is_a?(String) && !raw.empty?
              tr = translate_str(raw, nil, nil, true)
              !tr.equal?(raw) ? match_encoding(tr, enc) : m
            else
              m
            end
          end
        end
        out
      rescue Exception
        text
      end

      def install_bitmap_hooks!
        return unless defined?(::Bitmap)
        return if @hooked_classes[::Bitmap]
        @hooked_classes[::Bitmap] = true

        ::Bitmap.class_eval do
          if method_defined?(:draw_text) && !method_defined?(:_retrom_orig_draw_text)
            alias_method :_retrom_orig_draw_text, :draw_text
            def draw_text(*args)
              if args.length == 2 || args.length == 3
                str = args[1]
                if str.is_a?(String)
                  tr = ::RetromTextHook::Runtime.translate_bitmap_text(str)
                  args[1] = tr unless tr.equal?(str)
                end
              elsif args.length >= 5
                str = args[4]
                if str.is_a?(String)
                  tr = ::RetromTextHook::Runtime.translate_bitmap_text(str)
                  args[4] = tr unless tr.equal?(str)
                end
              end
              _retrom_orig_draw_text(*args)
            end
          end

          if method_defined?(:text_size) && !method_defined?(:_retrom_orig_text_size)
            alias_method :_retrom_orig_text_size, :text_size
            def text_size(str)
              if str.is_a?(String)
                str = ::RetromTextHook::Runtime.translate_bitmap_text(str)
              end
              _retrom_orig_text_size(str)
            end
          end
        end
      end

      def install_game_message_hooks!
        return unless defined?(::Game_Message)
        klass = ::Game_Message
        return if @hooked_classes[klass]
        @hooked_classes[klass] = true

        klass.class_eval do
          if method_defined?(:all_text) && !method_defined?(:_retrom_orig_all_text)
            alias_method :_retrom_orig_all_text, :all_text
            def all_text(*args)
              res = _retrom_orig_all_text(*args)
              res.is_a?(String) ? ::RetromTextHook::Runtime.translate_str(res) : res
            end
          end

          if method_defined?(:add) && !method_defined?(:_retrom_orig_add)
            alias_method :_retrom_orig_add, :add
            def add(text, *rest)
              if text.is_a?(String) && !text.empty?
                text = ::RetromTextHook::Runtime.translate_str(text)
              end
              _retrom_orig_add(text, *rest)
            end
          end

          if method_defined?(:choices) && !method_defined?(:_retrom_orig_choices)
            alias_method :_retrom_orig_choices, :choices
            def choices
              arr = _retrom_orig_choices
              if arr.is_a?(Array) && ::RetromTextHook.active?
                i = 0
                len = arr.length
                while i < len
                  v = arr[i]
                  if v.is_a?(String) && !v.empty?
                    tr = ::RetromTextHook::Runtime.translate_str(v)
                    arr[i] = tr unless tr.equal?(v)
                  end
                  i += 1
                end
              end
              arr
            end
          end
        end
      end

      def install_window_base_hooks!
        return unless defined?(::Window_Base)
        klass = ::Window_Base
        return if @hooked_classes[klass]
        @hooked_classes[klass] = true

        klass.class_eval do
          if method_defined?(:actor_name) && !method_defined?(:_retrom_orig_actor_name)
            alias_method :_retrom_orig_actor_name, :actor_name
            def actor_name(n)
              res = _retrom_orig_actor_name(n)
              res.is_a?(String) ? ::RetromTextHook::Runtime.translate_str(res, nil, nil, true) : res
            end
          end

          if method_defined?(:party_member_name) && !method_defined?(:_retrom_orig_party_member_name)
            alias_method :_retrom_orig_party_member_name, :party_member_name
            def party_member_name(n)
              res = _retrom_orig_party_member_name(n)
              res.is_a?(String) ? ::RetromTextHook::Runtime.translate_str(res, nil, nil, true) : res
            end
          end

          if method_defined?(:convert_escape_characters) && !method_defined?(:_retrom_orig_convert_escape_characters)
            alias_method :_retrom_orig_convert_escape_characters, :convert_escape_characters
            def convert_escape_characters(text, *rest)
              if ::RetromTextHook::Runtime.in_convert_escape? || !text.is_a?(String) || text.empty?
                return _retrom_orig_convert_escape_characters(text, *rest)
              end
              ::RetromTextHook::Runtime.with_convert_escape do
                tr = ::RetromTextHook::Runtime.translate_str(text)
                unless respond_to?(:actor_name) && respond_to?(:party_member_name)
                  tr = ::RetromTextHook::Runtime.translate_actor_escapes_for_display(tr)
                end
                _retrom_orig_convert_escape_characters(tr, *rest)
              end
            end
          end

          if method_defined?(:draw_text_ex) && !method_defined?(:_retrom_orig_draw_text_ex)
            alias_method :_retrom_orig_draw_text_ex, :draw_text_ex
            def draw_text_ex(x, y, text, *rest)
              if text.is_a?(String) && !text.empty?
                text = ::RetromTextHook::Runtime.translate_str(text)
              end
              ::RetromTextHook::Runtime.with_draw_text_ex do
                _retrom_orig_draw_text_ex(x, y, text, *rest)
              end
            end
          end

          if method_defined?(:process_normal_character) && !method_defined?(:_retrom_orig_process_normal_character)
            alias_method :_retrom_orig_process_normal_character, :process_normal_character
            def process_normal_character(*args)
              ::RetromTextHook::Runtime.with_draw_text_ex do
                _retrom_orig_process_normal_character(*args)
              end
            end
          end
        end
      end

      def install_window_message_hooks!
        return unless defined?(::Window_Message)
        klass = ::Window_Message
        return if @hooked_classes[klass]
        @hooked_classes[klass] = true

        klass.class_eval do
          if method_defined?(:start_message) && !method_defined?(:_retrom_orig_start_message)
            alias_method :_retrom_orig_start_message, :start_message
            def start_message(*args)
              if defined?($game_message) && $game_message && $game_message.respond_to?(:texts) && !$game_message.respond_to?(:all_text)
                texts = $game_message.texts
                if texts.is_a?(Array) && !texts.empty? && texts.all? { |t| t.is_a?(String) }
                  orig_enc = texts[0].encoding
                  block = ::RetromTextHook::Runtime.join_lines_preserving_encoding(texts)
                  tr = ::RetromTextHook::Runtime.translate_str(block)
                  if !tr.equal?(block) && tr != block
                    tlines = tr.split("\n", -1).map { |l| ::RetromTextHook::Runtime.match_encoding(l, orig_enc) }
                    texts.replace(tlines)
                  end
                end
              end
              _retrom_orig_start_message(*args)
            end
          end

          if method_defined?(:convert_escape_characters) &&
             instance_method(:convert_escape_characters).owner == klass &&
             !method_defined?(:_retrom_orig_wm_convert_escape_characters)
            alias_method :_retrom_orig_wm_convert_escape_characters, :convert_escape_characters
            def convert_escape_characters(text, *rest)
              if ::RetromTextHook::Runtime.in_convert_escape? || !text.is_a?(String) || text.empty?
                return _retrom_orig_wm_convert_escape_characters(text, *rest)
              end
              ::RetromTextHook::Runtime.with_convert_escape do
                tr = ::RetromTextHook::Runtime.translate_str(text)
                unless respond_to?(:actor_name) && respond_to?(:party_member_name)
                  tr = ::RetromTextHook::Runtime.translate_actor_escapes_for_display(tr)
                end
                _retrom_orig_wm_convert_escape_characters(tr, *rest)
              end
            end
          end

          if method_defined?(:convert_special_characters) && !method_defined?(:_retrom_orig_convert_special_characters)
            alias_method :_retrom_orig_convert_special_characters, :convert_special_characters
            def convert_special_characters(*args)
              if instance_variable_defined?(:@text) && @text.is_a?(String) && !@text.empty?
                @text = ::RetromTextHook::Runtime.translate_str(@text)
                @text = ::RetromTextHook::Runtime.translate_actor_escapes_for_display(@text)
              end
              _retrom_orig_convert_special_characters(*args)
            end
          end

          if ::RetromTextHook::Runtime.rgss_version == 1 && method_defined?(:refresh) && !method_defined?(:_retrom_orig_refresh)
            alias_method :_retrom_orig_refresh, :refresh
            def refresh(*args)
              if defined?($game_temp) && $game_temp && $game_temp.respond_to?(:message_text) && $game_temp.respond_to?(:message_text=)
                msg = $game_temp.message_text
                if msg.is_a?(String) && !msg.empty?
                  tr = ::RetromTextHook::Runtime.translate_str(msg)
                  tr = ::RetromTextHook::Runtime.translate_actor_escapes_for_display(tr)
                  $game_temp.message_text = tr unless tr.equal?(msg)
                end
              end
              _retrom_orig_refresh(*args)
            end
          end
        end
      end

      def install_runtime_hooks!
        return if @all_hooked || !::RetromTextHook.active?
        install_bitmap_hooks!
        install_game_message_hooks!
        install_window_base_hooks!
        install_window_message_hooks!
        if defined?(::Bitmap) && @hooked_classes[::Bitmap] &&
           defined?(::Window_Base) && @hooked_classes[::Window_Base] &&
           defined?(::Window_Message) && @hooked_classes[::Window_Message] &&
           (rgss_version == 1 || (defined?(::Game_Message) && @hooked_classes[::Game_Message]))
          @all_hooked = true
        end
      rescue Exception
        nil
      end

      def install_bootstrap_hooks!
        return unless ::RetromTextHook.active?
        install_bitmap_hooks!

        ::Kernel.module_eval do
          if (method_defined?(:load_data) || private_method_defined?(:load_data)) &&
             !method_defined?(:_retrom_orig_load_data) && !private_method_defined?(:_retrom_orig_load_data)
            alias_method :_retrom_orig_load_data, :load_data
            module_function :_retrom_orig_load_data
            def load_data(filename, *rest)
              obj = _retrom_orig_load_data(filename, *rest)
              return obj if !rest.empty? && rest[0]
              ::RetromTextHook::Runtime.translate_loaded_data(filename, obj)
            end
            module_function :load_data
          end

          if (method_defined?(:rgss_main) || private_method_defined?(:rgss_main)) &&
             !method_defined?(:_retrom_orig_rgss_main) && !private_method_defined?(:_retrom_orig_rgss_main)
            alias_method :_retrom_orig_rgss_main, :rgss_main
            module_function :_retrom_orig_rgss_main
            def rgss_main(&block)
              ::RetromTextHook::Runtime.install_runtime_hooks!
              _retrom_orig_rgss_main(&block)
            end
            module_function :rgss_main
          end
        end

        if defined?(::Graphics)
          ::Graphics.singleton_class.class_eval do
            if method_defined?(:update) && !method_defined?(:_retrom_orig_update)
              alias_method :_retrom_orig_update, :update
              def update(*args)
                ::RetromTextHook::Runtime.install_runtime_hooks!
                _retrom_orig_update(*args)
              end
            end

            if method_defined?(:transition) && !method_defined?(:_retrom_orig_transition)
              alias_method :_retrom_orig_transition, :transition
              def transition(*args)
                ::RetromTextHook::Runtime.install_runtime_hooks!
                _retrom_orig_transition(*args)
              end
            end
          end
        end
      end
    end
  end
end

::RetromTextHook::Runtime.install_bootstrap_hooks!

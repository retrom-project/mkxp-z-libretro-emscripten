"""Restore legacy Ruby no-op taint APIs and frozen Win32API tolerance in the RGSS sandbox."""

import argparse
from pathlib import Path
import zipfile


ANCHOR = '        SANDBOX_AWAIT(rb_define_method, sb()->rb_mKernel(), "type", (VALUE (*)(ANYARGS))legacy_kernel_type, 0);\n'
COMPATIBILITY = '''
        // Ruby 3.2 removed the taint APIs used by older RGSS scripts. Preserve
        // Ruby 2.7-3.1's no-op semantics inside the existing sandbox boundary.
        SANDBOX_AWAIT(rb_eval_string, R"ruby(
class Object
  def taint; self; end
  alias untaint taint
  alias trust taint
  alias untrust taint
  def tainted?; false; end
  alias untrusted? tainted?
end
)ruby");
'''

WIN32_OLD = (
    "\t\tif TOLERATE_ERRORS\n"
    '\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}") if !@called\n'
    "\t\t\t@called = true\n"
    "\t\t\treturn 0\n"
)
WIN32_NEW = (
    "\t\tif TOLERATE_ERRORS\n"
    "\t\t\tif frozen?\n"
    "\t\t\t\t@@frozen_called ||= {}\n"
    "\t\t\t\tkey = [@dll, @func]\n"
    "\t\t\t\tunless @@frozen_called[key]\n"
    '\t\t\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}")\n'
    "\t\t\t\t\t@@frozen_called[key] = true\n"
    "\t\t\t\tend\n"
    "\t\t\telse\n"
    '\t\t\t\tSystem.puts("[Win32API] [#{@dll}:#{@func}] #{args.to_s}") if !@called\n'
    "\t\t\t\t@called = true\n"
    "\t\t\tend\n"
    "\t\t\treturn 0\n"
)


def patch_binding(source: str) -> str:
    if source.count(ANCHOR) != 1 or COMPATIBILITY in source:
        raise ValueError("MKXP_RUBY_COMPAT_SOURCE_INVALID")
    return source.replace(ANCHOR, ANCHOR + COMPATIBILITY)


def patch_win32_wrap(source: str) -> str:
    if source.count(WIN32_OLD) != 1 or "@@frozen_called" in source:
        raise ValueError("MKXP_WIN32_WRAP_SOURCE_INVALID")
    return source.replace(WIN32_OLD, WIN32_NEW, 1)


def patch_preload_archive(archive: Path) -> None:
    if not archive.is_file():
        raise ValueError("MKXP_WIN32_WRAP_ARCHIVE_MISSING")
    entries: list[tuple[str, bytes, int]] = []
    found = False
    with zipfile.ZipFile(archive, "r") as zin:
        for info in sorted(zin.infolist(), key=lambda item: item.filename):
            data = zin.read(info.filename)
            if info.filename == "win32_wrap.rb":
                found = True
                data = patch_win32_wrap(data.decode("utf-8")).encode("utf-8")
            entries.append((info.filename, data, info.compress_type))
    if not found:
        raise ValueError("MKXP_WIN32_WRAP_ARCHIVE_INVALID")
    temporary = archive.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporary, "w") as zout:
        for filename, data, compress_type in entries:
            info = zipfile.ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = compress_type
            info.external_attr = 0o644 << 16
            zout.writestr(info, data)
    temporary.replace(archive)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    root = parser.parse_args().source
    binding = root / "mkxp-z/binding-sandbox/binding-sandbox.cpp"
    binding.write_text(patch_binding(binding.read_text()), encoding="utf-8")
    preload = root / "mkxp-z/libretro/build/libretro-stage1/preload.zip"
    patch_preload_archive(preload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

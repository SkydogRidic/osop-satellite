"""Validate an upload without extracting user-controlled paths."""
import io
import re
import stat
import zipfile
import zlib
from pathlib import Path

MODULES = ("controller", "scheduler", "loss_recovery", "reorder")
ALLOWED = {f"{module}.{ext}" for module in MODULES for ext in ("cc", "hh")}
MAX_SIZE = 2 * 1024 * 1024
# For internally generated ZIPs only. The source limit is checked separately.
MAX_ARCHIVE_SIZE = MAX_SIZE + 8192

# This is an early diagnostic, not the sandbox. Keep strings as literal tokens
# so that removing them cannot join adjacent identifiers.
_LEXEMES = re.compile(
    r'//[^\n]*|/\*.*?\*/|R"(?P<tag>[^\s()\\]{0,16})\(.*?\)(?P=tag)"'
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'", re.S)


def check_calls(code, forbidden):
    code = _LEXEMES.sub(lambda m: ' ' if m[0].startswith('/') else '0',
                        re.sub(r'\\\r?\n', '', code))
    blocked = set(forbidden)
    # Student-defined policy callbacks sometimes share a name with a socket
    # function. Only recognise definitions, not declarations of system APIs.
    local = set(re.findall(r'\b(accept|link)\s*\([^;{}]{0,512}\)\s*(?:const\s*)?\{', code))
    for match in re.finditer(r'\b([A-Za-z_]\w*)\s*\(', code):
        name = match[1]
        if name not in blocked:
            continue
        prefix = code[max(0, match.start() - 96):match.start()].rstrip()
        member = prefix.endswith(('.', '->')) or re.search(
            r'\b(?:Controller|LossRecovery|ReorderBuffer|Scheduler)\s*::$', prefix)
        if member and name in {"accept", "link", "remove", "open", "send", "bind", "signal", "raise"}:
            continue
        if name in local and not prefix.endswith('::'):
            continue
        if re.search(r'\bstd\s*::$', prefix):
            if name == 'bind':
                continue
            if name == 'remove':
                # Distinguish the multi-argument algorithm from file removal.
                level = commas = 0
                for ch in code[match.end():match.end()+1024]:
                    if ch in '([{':
                        level += 1
                    elif ch in ')]}':
                        if not level:
                            break
                        level -= 1
                    elif ch == ',' and not level:
                        commas += 1
                if commas >= 2:
                    continue
        raise ValueError(f"文件包含危险函数调用: {name}")


def package_modules(parts):
    """Keep one immutable submission per form, including only the selected files."""
    sources = {}
    selected = set()
    remaining = MAX_SIZE
    for module, name, stream in parts:
        if module not in MODULES:
            raise ValueError("未知的文件字段，请按模块名提交")
        if name not in (f"{module}.cc", f"{module}.hh"):
            raise ValueError(f"{module} 仅接受 {module}.cc 和 {module}.hh")
        if name in sources:
            raise ValueError(f"{name} 重复提交，请只保留一份")
        data = stream.read(remaining + 1)
        if len(data) > remaining:
            raise ValueError("所有模块文件的总大小不能超过 2 MiB")
        if not data.strip():
            raise ValueError(f"{name} 不能为空")
        sources[name] = data
        remaining -= len(data)
        selected.add(module)
    if not sources:
        raise ValueError("请至少选择一个模块文件")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(sources):
            archive.writestr(name, sources[name])
    buf.seek(0)
    label = "-".join(module for module in MODULES if module in selected)
    return f"{label}.zip", buf


def read_sources(filename, content):
    ext = Path(filename).suffix.lower()
    if not 0 < len(content) <= (MAX_ARCHIVE_SIZE if ext == '.zip' else MAX_SIZE):
        raise ValueError("提交文件大小必须在 1 B 到 2 MiB 之间")
    if ext in (".cc", ".cpp", ".c"):
        stem = Path(filename).stem
        if stem not in MODULES or filename != Path(filename).name:
            raise ValueError("单文件请用 controller、scheduler、loss_recovery 或 reorder 作为文件名，区分大小写")
        sources = {f"{stem}.cc": content}
    elif ext == ".zip":
        sources = {}
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                total = 0
                for entry in archive.infolist():
                    name = entry.filename
                    if (name != entry.orig_filename or name not in ALLOWED or name in sources
                            or entry.flag_bits & 1 or entry.is_dir()
                            or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                            or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                        raise ValueError("ZIP 根目录仅允许四个模块的 .cc 和 .hh 普通文件，不得重名")
                    total += entry.file_size
                    if total > MAX_SIZE or not entry.file_size:
                        raise ValueError("解压后总大小不得超过 2 MiB，文件内容不能为空")
                    sources[name] = archive.read(entry)
        except (zipfile.BadZipFile, EOFError, RuntimeError, OSError, zlib.error) as exc:
            raise ValueError("ZIP 文件无法读取") from exc
        if not sources:
            raise ValueError("ZIP 为空")
    else:
        raise ValueError("只接受 ZIP、.cc、.cpp 或 .c")
    for name, data in sources.items():
        if b"\0" in data or not data.strip():
            raise ValueError(f"{name} 必须为非空源文件")
        try:
            data.decode("utf-8")
        except UnicodeError as exc:
            raise ValueError(f"{name} 必须为 UTF-8 文本") from exc
    return sources


def find_submission(directory, algorithm):
    files = [p for p in Path(directory).iterdir()
             if p.is_file() and p.stem == algorithm and p.suffix.lower() in (".zip", ".c", ".cc", ".cpp")]
    if len(files) != 1:
        raise FileNotFoundError("未找到唯一的原始提交")
    return files[0]

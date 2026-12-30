"""Compile and execute in separate Linux namespaces, without host networking or credentials."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from . import RUN_CONFIG, TEMPLATE, InvalidRun, paths, trace_path
from .submission import read_sources

HERE = Path(__file__).resolve().parent
COMPILER_LOG_LIMIT = 32 * 1024


class BuildError(RuntimeError):
    pass


def _compiler_output(stream):
    """Keep early warnings and the final diagnostic without loading a whole build log."""
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    if size > COMPILER_LOG_LIMIT:
        half = COMPILER_LOG_LIMIT // 2
        head = stream.read(half)
        stream.seek(-half, os.SEEK_END)
        data = head + "\n……编译输出超过 32 KiB，已省略中间部分……\n".encode() + stream.read(half)
    else:
        data = stream.read(COMPILER_LOG_LIMIT)
    text = data.decode("utf-8", errors="replace")
    return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t").strip()


def endpoint_reason(detail):
    # Only expose fixed diagnoses, never raw sandbox or host diagnostics.
    for symptom, reason in (
        ("invalid delivered payload", "交付报文的长度或载荷内容错误"),
        ("invalid delivered datagram", "交付报文格式错误"),
        ("invalid reorder feedback", "乱序模块返回的反馈或交付数量无效"),
        ("no data within 5 s", "启动后 5 秒内链路未收到数据"),
        ("invalid ACK", "确认报文格式错误"),
        ("invalid data", "数据报文格式或来源错误"),
        ("invalid packet", "报文格式错误"),
        ("sender exited early", "发送端提前退出，请检查发送端调试输出"),
        ("reorder exited early", "乱序模块提前退出，请检查乱序模块调试输出"),
        ("receiver exited early", "接收端提前退出"),
        ("receiver did not finish", "接收端未能及时处理完报文"),
    ):
        if symptom in detail:
            return reason
    return "收发程序异常退出或报文无效"


def isolated(command, mounts, timeout, *, stdout=None, fds=(), window=1024):
    nproc = int(os.getenv("LAB_NPROC", "256"))
    if nproc < 1:
        raise ValueError("LAB_NPROC 须为正整数")
    args = ["prlimit", "--as=1073741824", "--fsize=134217728", f"--nproc={nproc}", "--nofile=128",
            f"--cpu={timeout}", "--core=0", "--", "bwrap", "--unshare-all", "--die-with-parent",
            "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "SENDER_MAX_WINDOW_SIZE", str(window),
            "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev",
            "--tmpfs", "/tmp"]
    for name in ("bin", "lib", "lib64"):
        if Path("/" + name).exists():
            args += ["--ro-bind", "/" + name, "/" + name]
    with TemporaryFile() as errors:
        result = subprocess.run(args + mounts + ["--"] + command, stdin=subprocess.DEVNULL,
                                stdout=stdout or errors, stderr=errors, pass_fds=fds, timeout=timeout)
        # Only the course Makefile's compiler output belongs in student logs.
        if not result.returncode:
            return _compiler_output(errors) if command[0] == "make" else None
        if command[0] == "make":
            detail = _compiler_output(errors)
        else:
            errors.seek(0)
            detail = errors.read(4096).decode(errors="replace")
        detail = detail or f"exit {result.returncode}"
        if command[:3] == ["python3", "-I", "/launch.py"] and result.returncode == 42:
            raise InvalidRun(endpoint_reason(detail))
        if command[0] == "make" and result.returncode == 2 and not any(
                msg in detail.lower() for msg in ("no space left", "cannot allocate memory",
                "resource temporarily unavailable", "killed signal", "permission denied",
                "command not found", "cannot fork", "input/output error")):
            raise BuildError(detail)
        raise RuntimeError(detail)


def _copy_project(source, work):
    for part in ("src", "datagrump"):
        (work / part).mkdir()
        for file in (source / part).iterdir():
            if file.suffix in (".cc", ".hh"):
                shutil.copyfile(file, work / part / file.name)
    shutil.copyfile(source / "Lab.mk", work / "Lab.mk")


def snapshot_template(upload_dir):
    """Pin teacher sources once per upload. Legacy jobs can race on first use."""
    dest = Path(upload_dir) / ".teacher-template"
    if not dest.is_dir():
        with TemporaryDirectory(dir=upload_dir) as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            _copy_project(TEMPLATE / "project", project)
            try:
                project.rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    return dest


def compile_project(work, submission=None, *, template=None):
    """Build the endpoints and relay. Return a displayable warning block, or an empty string."""
    missing = [name for name in ("python3", "make", "g++") if not shutil.which(name, path="/usr/bin:/bin")]
    if missing:
        raise RuntimeError("隔离环境 /usr/bin 或 /bin 中缺少 " + ", ".join(missing))
    work = Path(work)
    _copy_project(template or TEMPLATE / "project", work)
    if submission:
        file = Path(submission)
        for name, code in read_sources(file.name, file.read_bytes()).items():
            (work / "datagrump" / name).write_bytes(code)
    messages = isolated(["make", "-sf", "Lab.mk", "-j2", "LAB_GRADED=1", "all"],
                        ["--bind", str(work), "/build", "--chdir", "/build"], 100)
    worker = work / "reorder-worker"
    if worker.is_symlink() or not worker.is_file() or not os.access(worker, os.X_OK):
        raise RuntimeError("未生成独立乱序模块，请核对教师模板版本")
    build_relay(work)
    if messages:
        return f"编译成功 · 编译警告与提示\n{messages}\n── 编译信息结束 ──"
    return ""


def build_relay(work):
    # Only trusted source is visible when building the independent link relay.
    isolated(["g++", "-O2", "-std=c++17", "-Wall", "-Wextra", "-Werror",
              "/link/relay.cc", "-o", "/build/relay"],
             ["--ro-bind", str(HERE / "mahimahi"), "/link", "--bind", str(work), "/build"], 60)
    for name in ("sender", "receiver", "relay"):
        exe = work / name
        if exe.is_symlink() or not exe.is_file() or not os.access(exe, os.X_OK):
            raise RuntimeError(f"未生成可执行的 {name}")


def run_round(work, scenario, seed, logdir, *, supplement=False, window=1024, cfg=None):
    work, logdir = Path(work), Path(logdir)
    cfg = cfg or RUN_CONFIG[scenario]
    duration = cfg["duration_s"]
    logdir.mkdir(parents=True, exist_ok=True)
    mounts = ["--ro-bind", str(HERE / "launch.py"), "/launch.py"]
    if not supplement:
        mounts += ["--setenv", "LAB_ENDPOINT_SAMPLES", "1"]
    if scenario == "basic":
        # Support submissions pinned to the previous classroom template.
        mounts += ["--setenv", "LAB_PRACTICE", "1"]
    if (work / "reorder-worker").is_file():
        mounts += ["--ro-bind", str(work / "reorder-worker"), "/reorder-worker"]
    for name in ("sender", "receiver", "relay"):
        mounts += ["--ro-bind", str(work / name), "/" + name]
    with ((logdir / "link.log").open("wb") as link, (logdir / "delivery.log").open("wb") as delivery,
          (logdir / "debug.json").open("wb") as debug):
        args = ["python3", "-I", "/launch.py", cfg["paths"], delivery.fileno(), debug.fileno(),
                duration, seed, int(supplement), cfg.get("background_flows", 0),
                cfg.get("background_bytes", 0), cfg.get("background_mbps_each", 0)]
        for i, path in enumerate(paths(cfg)):
            for key in ("uplink_file", "downlink_file"):
                dest = f"/trace-{i}-{key}"
                mounts += ["--ro-bind", str(trace_path(path[key])), dest]
                args.append(dest)
            args.extend([path["delay_ms"], path["buffer_bytes"], path["loss_rate"]])
        isolated(list(map(str, args)), mounts, duration + 15, stdout=link, fds=(delivery.fileno(), debug.fileno()),
                 window=window)


def diagnostics(directory):
    # Private to the submitting user and teachers. Never merge these streams into measurements.
    path = Path(directory) / "debug.json"
    if not path.exists() or not path.stat().st_size:
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def round_log(directory):
    """Bound all main/supplement output together. Each active endpoint gets a fair share."""
    parts = []
    for label, folder in (("主测", Path(directory)), ("补测", Path(directory) / "supplement")):
        output = diagnostics(folder)
        for key, source in (("sender", "发送端"), ("reorder", "乱序模块")):
            if output.get(key):
                parts.append((f"{label} · {source}", output[key].encode("utf-8")))
    if not parts:
        return ""
    budget = 256 * 1024 - 1024
    limits = {}
    for i, (label, data) in enumerate(sorted(parts, key=lambda part: len(part[1]))):
        limits[label] = min(len(data), budget // (len(parts) - i))
        budget -= limits[label]
    lines = []
    for label, data in parts:
        text = data[:limits[label]].decode("utf-8", errors="ignore")
        text = "".join(c for c in text if c.isprintable() or c in "\n\t")
        lines.extend([f"── {label} ──", text.rstrip()])
        if len(data) > limits[label]:
            lines.append("… 输出已截断，每轮调试日志总上限 256 KiB")
    return "\n".join(lines)

"""Course-specific runner shared by the CLI and Dramatiq workers."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT if (ROOT / "Lab.mk").is_file() else ROOT / "project_template"
SCENARIOS = json.loads((TEMPLATE / "experiment/scenarios/scenario_config.json").read_text(encoding="utf-8"))
SEEDS = (202601, 202602, 202603)
PAYLOAD = 1404
WIRE = 1500

# Only SCENARIOS is exposed as a set of graded choices. Both directions of
# the lab link offer one 1,500-byte transmission every 4 ms.
BASIC = dict(label="基础网络", paths=1, duration_s=20, delay_ms=50, buffer_bytes=24000,
             loss_rate=0.0, uplink_file="basic.up", downlink_file="basic.up",
             score_weights={}, max_score=None)
RUN_CONFIG = {**SCENARIOS, "basic": BASIC}


def task_scope(trace):
    """Stable DB identifiers keep retries and old graded submissions unambiguous."""
    if trace == "basic":
        return "practice", trace
    if trace.startswith("debug-") and trace[6:] in SCENARIOS:
        return "debug", trace[6:]
    if trace in SCENARIOS:
        return "official", trace
    raise ValueError("未知的实验任务类型")


def check_mode(mode, scenario):
    if not ((mode == "practice" and scenario == "basic")
            or (mode in ("debug", "official") and scenario in SCENARIOS)):
        raise ValueError("任务类型与实验环境不匹配")


class InvalidRun(RuntimeError):
    """Confirmed endpoint or delivery failure. Infrastructure errors must propagate."""


def paths(config):
    return [config] if config["paths"] == 1 else [config["path_a"], config["path_b"]]


def trace_path(name):
    path = TEMPLATE / "experiment/scenarios/generated" / name
    if not path.is_file():
        path = TEMPLATE / "trace" / name
    if not path.is_file():
        raise FileNotFoundError(f"缺少链路时间表 {name}")
    return path


def course_traces():
    result = {}
    for name, config in SCENARIOS.items():
        for path in paths(config):
            trace_path(path["uplink_file"])
            trace_path(path["downlink_file"])
        links = [{key: link[key] for key in
                  ("uplink_file", "downlink_file", "delay_ms", "buffer_bytes", "loss_rate")}
                 for link in paths(config)]
        single = links[0] if len(links) == 1 else {}
        # Non-null scalar DB fields are legacy placeholders on multipath tasks.
        # The two physical links are kept separately for queries and display.
        result[name] = {
            "paths": links, "block": False,
            "delay": single.get("delay_ms", 0), "buffer_size": single.get("buffer_bytes", 0),
            "loss_rate": single.get("loss_rate", 0),
            "uplink_file": single.get("uplink_file"), "downlink_file": single.get("downlink_file"),
            "label": config["label"], "max_score": config["max_score"],
            "duration_s": config["duration_s"], "score_weights": config["score_weights"],
        }
    return result


MODE_LABELS = {"practice": "基础练习", "debug": "算法调试", "official": "正式评测"}


def task_configs(course):
    """Additional internal IDs never appear in the official course catalogue."""
    cases = course["trace"]
    basic = dict(BASIC, paths=[{k: BASIC[k] for k in ("delay_ms", "buffer_bytes", "loss_rate",
                                                      "uplink_file", "downlink_file")}],
                 delay=BASIC["delay_ms"], buffer_size=BASIC["buffer_bytes"], block=False)
    return {**cases, **{"debug-" + key: value for key, value in cases.items()}, "basic": basic}

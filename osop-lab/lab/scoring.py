"""Grade a single complete run. Missing/invalid inputs never imply a passing grade."""
import math
import statistics

from . import PAYLOAD, WIRE, SCENARIOS


def invalid(scenario, reason):
    return {"scenario": scenario, "valid": False, "raw_score": 0, "final_score": 0,
            "max_score": SCENARIOS[scenario]["max_score"], "components": {}, "reason": reason}


def ratio(value, target):
    if target <= 0:
        raise ValueError("目标容量必须为正")
    return min(100.0, 100.0 * value / target)


def delay_score(value, lower, upper):
    return min(100.0, max(0.0, 100.0 * (upper - value) / (upper - lower)))


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("缺少有效非负值")
    return value


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("计数必须为非负整数")
    return value


def correctness_errors(m):
    """Only protocol violations and missing samples disqualify a run."""
    errors = []
    try:
        if m["compile_ok"] is not True:
            errors.append("编译失败")
        if m["run_ok"] is not True:
            errors.append("程序未正常运行")
        sent, delivered = count(m["first_sent"]), count(m["delivered"])
        if not delivered:
            errors.append("无有效交付样本")
        if delivered > sent or count(m.get("invalid_delivery_count", 0)):
            errors.append("存在未收到或内容无效的交付报文")
        if count(m["duplicate_delivery_count"]):
            errors.append(f"重复交付 {m['duplicate_delivery_count']} 次")
        if count(m["out_of_order_count"]):
            errors.append(f"交付序号回退 {m['out_of_order_count']} 次")
    except (KeyError, TypeError, ValueError):
        errors.append("缺少有效的运行或交付计数")
    return errors


def correctness_ok(m):
    return not correctness_errors(m)


def evaluate(scenario, m, *, cfg=None):
    cfg = cfg or SCENARIOS[scenario]
    errors = correctness_errors(m)
    if errors:
        return invalid(scenario, "、".join(errors))
    try:
        if count(m["duration_s"]) != cfg["duration_s"]:
            return invalid(scenario, "测试时长不完整")
        goodput = number(m["goodput_mbps"])
        parts = {}
        for key in cfg["score_weights"]:
            if key == "goodput":
                score = ratio(goodput, number(m["capacity_mbps"]) * .9)
            elif key == "utilization":
                residual = cfg.get("link_mbps", 100) - cfg["background_flows"] * cfg["background_mbps_each"]
                score = ratio(goodput, residual * PAYLOAD / WIRE * .95)
            elif key == "queueing_delay":
                bounds = (.5, 2) if scenario == "datacenter" else (20, 500)
                score = delay_score(number(m["queueing_delay_p95_ms"]), *bounds)
            elif key == "loss_recovery":
                lost, recovered = count(m["first_lost"]), count(m["recovered_1s"])
                if not lost or recovered > lost:
                    return invalid(scenario, "无有效首发丢包样本或恢复计数异常")
                score = ratio(recovered, lost)
            elif key == "reorder_and_delay":
                score = delay_score(number(m["reorder_p95_ms"]), 60, 1000)
            elif key == "scheduling":
                if "outages" in cfg:
                    score = (ratio(number(m["b_during_a_outage_mbps"]), cfg["path_b"]["link_mbps"] * .9)
                             + ratio(number(m["a_during_b_outage_mbps"]), cfg["path_a"]["link_mbps"] * .9)) / 2
                else:
                    score = (ratio(number(m["b_40_43_mbps"]), 36)
                             + ratio(number(m["a_45_48_mbps"]), 18)) / 2
            elif key in ("stability", "adaptation"):
                series = list(map(number, m["goodput_by_second"]))
                if len(series) != cfg["duration_s"]:
                    return invalid(scenario, "逐秒记录不完整")
                if key == "stability":
                    mean = statistics.fmean(series)
                    score = max(0, 100 * (1 - statistics.pstdev(series) / mean)) if mean else 0
                else:
                    capacities = list(map(number, m["capacity_by_second"]))
                    if len(capacities) != len(series):
                        return invalid(scenario, "移动网络逐秒容量不完整")
                    score = statistics.fmean(ratio(g, c * .9) for g, c in zip(series, capacities))
            else:
                raise ValueError(f"未知评分项 {key}")
            parts[key] = score
        raw = sum(parts[k] * weight for k, weight in cfg["score_weights"].items())
        return {"scenario": scenario, "valid": True, "components": {k: round(v, 4) for k,v in parts.items()},
                "raw_score": round(raw, 4), "max_score": cfg["max_score"],
                "final_score": round(raw * cfg["max_score"] / 100, 4)}
    except (KeyError, ValueError, TypeError, OverflowError) as error:
        return invalid(scenario, f"指标缺失或不合法 {error}")


def summarize(scenario, rounds):
    if len(rounds) != 3 or any(r["scenario"] != scenario for r in rounds):
        raise ValueError("每个环境须完成三次测量")
    median = sorted(rounds, key=lambda r: r["final_score"])[1]
    return {"scenario": scenario, "max_score": SCENARIOS[scenario]["max_score"],
            "final_score": median["final_score"], "components": median["components"],
            "rounds": rounds}

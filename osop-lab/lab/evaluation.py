"""Official course assessment. The caller chooses environments, never thresholds or seeds."""
import hashlib
import json
import math
import os
from pathlib import Path

from . import SCENARIOS, RUN_CONFIG, SEEDS, InvalidRun, check_mode, paths, trace_path
from .metrics import BITS, BackgroundFlowError, check_background, collect
from .runner import diagnostics, round_log, run_round
from .scoring import correctness_errors, correctness_ok, count, evaluate, invalid, number, summarize


def mark_small_sample(row):
    """Advisory only. Keep the computed score and the original sample counts."""
    row.pop("sample_notice", None)
    metrics = row.get("metrics", {})
    samples = metrics.get("eligible_sent", metrics.get("first_sent"))
    try:
        threshold = int(os.getenv("LAB_SAMPLE_REVIEW_BELOW", "100"))
    except ValueError:
        threshold = 100
    if type(samples) is int and 0 < samples < threshold:
        row["sample_notice"] = f"有效首发仅 {samples} 个，少于 {threshold} 个，请教师复核。该提示不扣分。"


def _run_identity(work, scenario, window, independent=False):
    """Only reuse measurements for the same executables, traces and grading setup."""
    files = [Path(work) / name for name in ("sender", "receiver", "reorder-worker", "relay")]
    files += [trace_path(link[key]) for link in paths(SCENARIOS[scenario])
              for key in ("uplink_file", "downlink_file")]
    files += [Path(__file__).with_name(name) for name in
              ("__init__.py", "evaluation.py", "launch.py", "metrics.py", "runner.py", "scoring.py")]
    if independent:
        files.append(Path(__file__).with_name("official.py"))
    return [scenario, window, SCENARIOS[scenario], list(SEEDS),
            [hashlib.sha256(path.read_bytes()).hexdigest() for path in files]]


def _completed_rounds(checkpoint, work, scenario, window, notice, independent=False):
    if not checkpoint or not checkpoint.exists():
        return []
    try:
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        if (not isinstance(saved, dict) or saved.get("task_file") != checkpoint.name
                or saved.get("identity") != _run_identity(work, scenario, window, independent)
                or not isinstance(saved.get("rounds"), list) or not 0 < len(saved["rounds"]) < len(SEEDS)):
            raise ValueError("进度与当前评测不匹配")
        rounds = saved["rounds"]
        _check_rounds(rounds, scenario, 4 if independent else 3, SCENARIOS[scenario]["max_score"])
    except (ValueError, TypeError, KeyError, OverflowError):
        notice("上次保留的轮次未通过校验或评测条件已变化，本次从第 1 轮开始。")
        return []
    notice(f"已核对并保留前 {len(rounds)} 轮结果，从第 {len(rounds) + 1} 轮继续评测。")
    return rounds


def _practice_row(metrics=None, error=None):
    if error is None:
        error = "、".join(correctness_errors(metrics))
    return dict(scenario="basic", valid=not error, components={}, final_score=None,
                max_score=None, raw_score=None, reason=error)


def assess(work, scenario, window=1024, progress=None, debug=None, *, notice=None, checkpoint=None,
           mode="official", independent=False):
    check_mode(mode, scenario)
    notice = notice or (lambda message: None)
    background = RUN_CONFIG[scenario].get("background_flows", 0)
    checkpoint = Path(checkpoint) if background and checkpoint and mode == "official" else None
    seeds = SEEDS if mode == "official" else SEEDS[:1]
    independent = independent and mode == "official"
    if independent:
        from . import official
        seeds = official.SEEDS
    rounds = _completed_rounds(checkpoint, work, scenario, window, notice, independent)
    completed = len(rounds)
    for index, seed in enumerate(seeds[completed:], start=completed + 1):
        params = {"cfg": official.prepare(scenario, index - 1, work)} if independent else {}
        metrics = None
        stage = "主测"
        try:
            for attempt in range(2):
                directory = Path(work) / (f"{scenario}-{seed}" + ("-retry" if attempt else ""))
                try:
                    run_round(work, scenario, seed, directory, window=window, **params)
                    metrics = collect(scenario, directory, **params)
                except BackgroundFlowError as exc:
                    if not background:
                        raise
                    label = f"第 {index} 轮" if independent else f"第 {index} 轮（随机种子 {seed}）"
                    if attempt:
                        if checkpoint and rounds:
                            write_report(checkpoint, {"task_file": checkpoint.name,
                                                      "identity": _run_identity(work, scenario, window, independent),
                                                      "rounds": rounds})
                        raise BackgroundFlowError(
                            f"{label}重试后仍未通过背景流检查。{exc}。已完成 {len(rounds)} 轮，"
                            "该环境暂不计分，请教师核查评测主机负载后重新入队。") from None
                    notice(f"{label}首次测量未通过背景流检查。{exc}。"
                           f"本次测量不计分，保留已完成的 {len(rounds)} 轮，仅自动重试本轮一次。")
                    continue
                if attempt:
                    notice(f"{label}重试通过背景流检查，采用本次测量结果。")
                break
            diag = diagnostics(directory)
            metrics["timeout_events"] = diag.get("timeouts")
            # Main-test observations are optional and never used by the scorer.
            if mode == "practice" or diag.get("samples"):
                metrics["sender_samples"] = diag.get("samples", [])
            if diag.get("receiver_samples"):
                metrics["receiver_samples"] = diag["receiver_samples"]
            if ("loss_recovery" in RUN_CONFIG[scenario]["score_weights"] and
                    correctness_ok(metrics) and not metrics["first_lost"]):
                stage = "固定丢包补测"
                extra_dir = directory / "supplement"
                run_round(work, scenario, seed, extra_dir, supplement=True, window=window, **params)
                extra = collect(scenario, extra_dir, **params)
                if not correctness_ok(extra):
                    raise InvalidRun("、".join(correctness_errors(extra)))
                metrics.update(first_lost=extra["first_lost"], recovered_1s=extra["recovered_1s"],
                               recovery_supplement=True)
            result = _practice_row(metrics) if mode == "practice" else evaluate(scenario, metrics, **params)
        except InvalidRun as exc:
            error = f"{stage}未通过，{exc}"
            result = _practice_row(error=error) if mode == "practice" else invalid(scenario, error)
        if metrics is not None:
            result["metrics"] = metrics
            if mode != "practice":
                mark_small_sample(result)
        if debug:
            text = round_log(directory)
            if text:
                debug(index, text)
        result["seed"] = seed
        rounds.append(result)
        if progress:
            progress(index, result)
    if mode == "official":
        if independent:
            return {**summarize(scenario, rounds), "measurement_version": 4, "suite": official.VERSION}
        return {**summarize(scenario, rounds), "measurement_version": 3}
    row = rounds[0]
    return dict(scenario=scenario, mode=mode, measurement_version=3, rounds=rounds,
                max_score=row["max_score"], final_score=row["final_score"], components=row["components"])


def write_report(path, report):
    path = Path(path)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    temp.replace(path)


def _check_counts(scenario, m, version, cfg=None):
    """Check the underlying counters even if the corresponding score hit its cap."""
    cfg = cfg or RUN_CONFIG[scenario]
    delivered = count(m.get("delivered"))
    sent = count(m.get("first_sent"))
    paths = m.get("attempts_by_path")
    if (not isinstance(paths, list) or len(paths) != cfg["paths"] or sum(map(count, paths)) < sent
            or not 0 < delivered <= sent
            or not math.isclose(m["goodput_mbps"], delivered * BITS / cfg["duration_s"])):
        raise ValueError("报告中的首发、交付及吞吐统计不一致")
    if version < 3:
        # Historic reports used a restricted first-send interval and a completeness gate.
        n, d = count(m.get("eligible_sent")), count(m.get("eligible_delivered"))
        if not (0 < n <= sent and 999 * n <= 1000 * d <= 1000 * n
                and d <= delivered and delivered - d <= sent - n):
            raise ValueError("历史报告中的有效样本计数不一致")
    else:
        n, d = sent, delivered
        missing = count(m.get("undelivered"))
        if (missing != sent - delivered or count(m.get("retransmissions")) != sum(paths) - sent
                or (m.get("first_missing") is None) != (missing == 0)):
            raise ValueError("未交付或重传计数不一致")
        if missing:
            count(m.get("first_missing"))
        count(m.get("out_of_order_arrivals"))
        if m.get("timeout_events") is not None:
            count(m["timeout_events"])
    if not math.isclose(number(m.get("unique_delivery_ratio")), d / n):
        raise ValueError("参考交付率与计数不一致")
    count(m.get("duplicate_arrivals"))
    number(m.get("queueing_delay_p95_ms"))
    if count(m.get("recovered_1s")) > count(m.get("first_lost")):
        raise ValueError("恢复数量异常")
    if "goodput_by_second" in m:
        series = m["goodput_by_second"]
        if not isinstance(series, list) or not math.isclose(sum(map(number, series)), delivered * BITS):
            raise ValueError("逐秒吞吐与交付统计不一致")
    total = count(m.get("background_packets"))
    if bool(total) != bool(cfg.get("background_flows", 0)):
        raise ValueError("背景流总数异常")
    if "background_by_second" in m or (version >= 2 and total):
        flows = m.get("background_by_second")
        if (not isinstance(flows, list) or any(not isinstance(stream, list)
                or any(type(n) is not int for n in stream) for stream in flows)):
            raise ValueError("背景流记录异常")
        check_background(cfg, dict(enumerate(flows)), total)


def _check_rounds(rounds, scenario, version, cap):
    seeds = SEEDS
    if version == 4:
        from . import official
        seeds = official.SEEDS
    for index, (seed, row) in enumerate(zip(seeds, rounds)):
        cfg = official.profile(scenario, index) if version == 4 else None
        if (not isinstance(row, dict) or row.get("scenario") != scenario or row.get("seed") != seed
                or row.get("max_score") != cap or type(row.get("valid")) is not bool
                or type(row.get("final_score")) not in (int, float) or not 0 <= row["final_score"] <= cap
                or not isinstance(row.get("components"), dict)
                or any(type(x) not in (int, float) or not 0 <= x <= 100 for x in row["components"].values())
                or not isinstance(row.get("metrics", {}), dict)):
            raise ValueError("轮次数据异常")
        if row["valid"]:
            if not row.get("metrics") or not row["components"]:
                raise ValueError("有效轮次缺少测量数据或分项成绩")
            metrics = row["metrics"]
            expected = evaluate(scenario, metrics, cfg=cfg)
            if any(expected[key] != row.get(key) for key in ("valid", "raw_score", "final_score", "components")):
                raise ValueError("轮次指标与分项成绩不一致")
            _check_counts(scenario, metrics, version, cfg=cfg)
        elif (row["final_score"] != 0 or row.get("raw_score") != 0 or row["components"]
              or not isinstance(row.get("reason"), str)):
            raise ValueError("零分轮次缺少失败原因或成绩异常")
        mark_small_sample(row)


def read_report(path, scenario, task_score, *, mode="official"):
    """Replay the recorded inputs to validate the report, never overwrite stored scores."""
    check_mode(mode, scenario)
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(report, dict) or report.get("scenario") != scenario
            or report.get("mode", "official") != mode):
        raise ValueError("报告环境不匹配")
    version = report.get("measurement_version", 1)
    if type(version) is not int or version not in (1, 2, 3, 4):
        raise ValueError("报告版本异常")
    if version == 4:
        from . import official
        if report.get("suite") != official.VERSION:
            raise ValueError("正式用例版本不匹配")
    rounds = report.get("rounds")
    if not isinstance(rounds, list) or len(rounds) != (len(SEEDS) if mode == "official" else 1):
        raise ValueError("报告轮次不完整")
    if mode != "official" and (version != 3 or task_score != 0):
        raise ValueError("非正式任务不能计入成绩")
    if mode == "practice":
        row = rounds[0]
        if (not isinstance(row, dict) or row.get("scenario") != scenario or row.get("seed") != SEEDS[0]
                or type(row.get("valid")) is not bool or not isinstance(row.get("metrics", {}), dict)
                or any(r.get("final_score") is not None or r.get("max_score") is not None
                       or r.get("components") != {} for r in (row, report)) or row.get("raw_score") is not None):
            raise ValueError("练习报告异常")
        if row["valid"]:
            m = row.get("metrics", {})
            if not correctness_ok(m) or m.get("duration_s") != RUN_CONFIG[scenario]["duration_s"]:
                raise ValueError("练习报告未通过正确性检查")
            _check_counts(scenario, m, version)
        elif not row.get("reason"):
            raise ValueError("练习报告缺少失败原因")
        json.dumps(report, allow_nan=False)
        return report
    cap = report.get("max_score")
    if type(cap) not in (int, float) or cap != SCENARIOS[scenario]["max_score"]:
        raise ValueError("报告缺少有效满分")
    _check_rounds(rounds, scenario, version, cap)
    median = sorted(rounds, key=lambda r: r["final_score"])[len(rounds) // 2]
    # The task table stores FLOAT, while reports retain four decimal places.
    if (report.get("final_score") != median["final_score"] or report.get("components") != median["components"]
            or (mode == "official" and abs(median["final_score"] - task_score) >= 0.0001)):
        raise ValueError("报告与任务成绩不一致")
    json.dumps(report, allow_nan=False)
    return report

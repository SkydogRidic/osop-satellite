"""Join bottleneck events with receiver events on the logical sequence and attempt ID."""
import math
from pathlib import Path
from . import RUN_CONFIG, WIRE, PAYLOAD, InvalidRun, paths, trace_path

SEC = 1_000_000_000
BITS = PAYLOAD * 8 / 1_000_000


def p95(samples):
    if not samples:
        raise ValueError("没有有效时延样本")
    samples.sort()
    return samples[math.ceil(.95 * len(samples)) - 1] / 1_000_000


def bucket_p95(buckets):
    # An idle second has no delay sample. It must not look like zero delay.
    return [p95(samples) if samples else None for samples in buckets]


def capacity(scenario, cfg=None):
    cfg = cfg or RUN_CONFIG[scenario]
    counts = [0] * cfg["duration_s"]
    for path in paths(cfg):
        with trace_path(path["uplink_file"]).open(encoding="ascii") as trace:
            for line in trace:
                second = int(line) // 1000
                if 0 <= second < len(counts):
                    counts[second] += 1
    return [n * WIRE * 8 / 1_000_000 for n in counts]


class BackgroundFlowError(ValueError):
    """The relay did not supply the configured background traffic."""


def check_background(cfg, counts, total):
    flows = cfg.get("background_flows", 0)
    expected = set(range(flows))
    if set(counts) != expected:
        raise BackgroundFlowError(
            f"背景流编号异常，应为 {sorted(expected)}，实际为 {sorted(counts)[:8]}，共 {len(counts)} 条")
    observed = sum(map(sum, counts.values()))
    if total != observed:
        raise BackgroundFlowError(f"背景流总包数异常，链路记录 {total} 包，逐秒合计 {observed} 包")
    if not flows:
        return
    duration = cfg["duration_s"]
    bits = 8 * cfg["background_bytes"]
    rate = cfg["background_mbps_each"] * 1_000_000
    target = rate / bits
    issues = []
    for flow in sorted(counts):
        series = counts[flow]
        if len(series) != duration:
            issues.append(f"背景流 {flow} 记录了 {len(series)} 秒，应为 {duration} 秒")
            continue
        # Compare bit counts directly so equality at the 5% and 1% limits passes.
        bad = [i for i, n in enumerate(series) if abs(n * bits - rate) * 100 > 5 * rate]
        if bad:
            samples = "、".join(f"第 {i + 1} 秒 {series[i]} 包" for i in bad[:4])
            if len(bad) > 4:
                samples += f"等共 {len(bad)} 秒"
            # A possible boundary shift is diagnostic only. Keep both checks.
            shifted = any((series[i] - target) * (series[j] - target) < 0
                          and abs(series[i] + series[j] - 2 * target) <= 2
                          for i, j in zip(bad, bad[1:]) if j == i + 1)
            issues.append(f"背景流 {flow} 在{samples}，目标 {target:.2f} 包/秒，允许偏差 5%"
                          + ("，相邻两秒合计接近目标，可能存在跨秒波动" if shifted else ""))
        sent = sum(series)
        if abs(sent * bits - rate * duration) * 100 > rate * duration:
            issues.append(f"背景流 {flow} 整轮 {sent} 包，平均 {sent / duration:.2f} 包/秒，"
                          f"目标 {target:.2f} 包/秒，允许偏差 1%")
    if issues:
        raise BackgroundFlowError("背景流持续时间或速率异常。" + "。".join(issues))


def collect(scenario, directory, *, cfg=None):
    directory = Path(directory)
    cfg = cfg or RUN_CONFIG[scenario]
    (a0, a1), (b0, b1) = cfg.get("outages", ((40, 43), (45, 48)))
    duration = cfg["duration_s"]
    end = duration * SEC
    sent, attempts, queues = {}, {}, []
    queue_samples = [[] for _ in range(duration)]
    timed_queues = True
    bg = None
    traffic, forwarded = {}, {}
    per_path = [0] * cfg["paths"]
    with (directory / "link.log").open() as stream:
        kind, start = next(stream).split()
        if kind != "S":
            raise ValueError("链路时钟缺失")
        start = int(start)
        for line in stream:
            if bg is not None:
                raise ValueError("链路结束后仍有事件")
            kind, *values = line.split()
            if kind == "T":
                when, seq, tx, path, lost = map(int, values)
                if not (0 <= when < end and 0 <= path < len(per_path) and tx not in attempts):
                    raise ValueError("传输时间、路径或传输编号异常")
                attempts[tx] = (seq, path, when, lost)
                per_path[path] += 1
                sent.setdefault(seq, (when, lost))
            elif kind == "A":
                clock, tx = map(int, values)
                if tx in forwarded or tx not in attempts or attempts[tx][3] or clock - start < attempts[tx][2]:
                    raise ValueError("链路转发与发送记录不符")
                forwarded[tx] = clock - start
            elif kind == "Q":
                delay = int(values[0])
                queues.append(delay)
                if len(values) == 1:  # Older relay logs have no departure time.
                    timed_queues = False
                else:
                    second = int(values[1])
                    if len(values) != 2 or not 0 <= second < duration:
                        raise ValueError("排队记录的出队时刻异常")
                    queue_samples[second].append(delay)
            elif kind == "F":
                try:
                    flow, *counts = map(int, values)
                except ValueError as exc:
                    raise BackgroundFlowError("背景流逐秒记录格式异常") from exc
                if flow in traffic:
                    raise BackgroundFlowError(f"背景流 {flow} 的逐秒记录重复")
                traffic[flow] = counts
            elif kind == "B":
                try:
                    bg, = map(int, values)
                except ValueError as exc:
                    raise BackgroundFlowError("背景流总包数记录格式异常") from exc
            else:
                raise ValueError("链路事件异常")
    if bg is None:
        raise ValueError("链路未正常结束")
    check_background(cfg, traffic, bg)
    # A final send may still be in a loopback socket at the deadline. Require a
    # complete prefix through the last attempt used for recovery/correctness.
    last = max((tx for tx, (_, _, t, _) in attempts.items() if t < end - SEC), default=-1)
    if last >= len(attempts) or any(tx not in attempts for tx in range(last + 1)):
        raise ValueError("链路入口记录缺失，无法正确计算首发样本")
    first, delivered, waits = {}, set(), []
    out_of_order = duplicates = duplicate_arrivals = reordered_arrivals = 0
    highest_arrival = highest_delivery = -1
    first_duplicate = first_regression = None
    by_second = [0] * duration
    arrivals = [[0] * duration for _ in per_path]
    wait_samples = [[] for _ in range(duration)]
    on_b = on_a = 0
    received_attempts = set()
    completed = False
    previous_time = 0
    with (directory / "delivery.log").open() as stream:
        if next(stream).strip() != "ready":
            raise ValueError("接收端未就绪")
        for line in stream:
            if completed:
                raise ValueError("接收端结束后仍有事件")
            if line.strip() == "end":
                completed = True
                continue
            kind, clock, sequence, *values = line.split()
            t, seq = int(clock) - start, int(sequence)
            if t < previous_time:
                raise ValueError("接收端时钟异常")
            previous_time = t
            if t >= end:
                continue
            if kind == "R":
                tx, path = map(int, values)
                number, route, when, lost = attempts[tx]
                if (number != seq or route != path or t < when or lost or tx in received_attempts
                        or tx not in forwarded or t < forwarded[tx]):
                    raise ValueError("接收记录与链路事件不符")
                received_attempts.add(tx)
                if seq in first:
                    duplicate_arrivals += 1
                    continue
                reordered_arrivals += seq < highest_arrival
                highest_arrival = max(highest_arrival, seq)
                first[seq] = t
                if scenario == "satellite":
                    arrivals[path][t // SEC] += 1
                on_b += path == 1 and a0 * SEC <= t < a1 * SEC
                on_a += path == 0 and b0 * SEC <= t < b1 * SEC
            elif kind == "D":
                size, tx = map(int, values)
                if size != PAYLOAD or tx not in received_attempts or attempts[tx][0] != seq:
                    raise InvalidRun(f"序号 {seq} 交付了未收到的数据或有效载荷长度异常")
                if seq in delivered:
                    duplicates += 1
                    if first_duplicate is None:
                        first_duplicate = seq
                    continue
                # A forward jump retires a gap. A later delivery into it is invalid.
                if seq < highest_delivery:
                    out_of_order += 1
                    if first_regression is None:
                        first_regression = [highest_delivery, seq]
                highest_delivery = max(highest_delivery, seq)
                delivered.add(seq)
                by_second[t // SEC] += 1
                waits.append(t - first[seq])
                if scenario == "satellite":
                    wait_samples[t // SEC].append(waits[-1])
            else:
                raise ValueError("接收事件异常")
    if not completed:
        raise ValueError("接收端事件日志不完整")
    recovered = losses = 0
    # Group both counters by original send time, excluding the last second.
    lost_by_second = [0] * (duration - 1) + [None]
    recovered_by_second = [0] * (duration - 1) + [None]
    for seq, (t, lost) in sent.items():
        if t < end - SEC and lost:
            in_time = seq in first and first[seq] - t <= SEC
            losses += 1
            recovered += in_time
            lost_by_second[t // SEC] += 1
            recovered_by_second[t // SEC] += in_time
    cap = capacity(scenario, cfg)
    missing = len(sent) - len(delivered)
    metrics = dict(compile_ok=True, run_ok=True, duration_s=duration,
                   first_sent=len(sent), attempts_by_path=per_path, delivered=len(delivered),
                   undelivered=missing, first_missing=min((s for s in sent if s not in delivered), default=None),
                   retransmissions=sum(per_path) - len(sent), out_of_order_arrivals=reordered_arrivals,
                   first_duplicate=first_duplicate, first_regression=first_regression,
                   duplicate_arrivals=duplicate_arrivals, background_packets=bg,
                   duplicate_delivery_count=duplicates, out_of_order_count=out_of_order,
                   unique_delivery_ratio=len(delivered) / len(sent) if sent else None,
                   first_lost=losses, recovered_1s=recovered,
                   goodput_mbps=len(delivered) * BITS / duration, capacity_mbps=sum(cap) / duration,
                   queueing_delay_p95_ms=p95(queues) if queues else None)
    # Only the compact per-second series survives the temporary log directory.
    # The full-run percentiles above always use all original packet samples.
    metrics.update(goodput_by_second=[n * BITS for n in by_second], capacity_by_second=cap,
                   first_lost_by_second=lost_by_second, recovered_1s_by_second=recovered_by_second)
    if timed_queues:
        metrics["queueing_delay_p95_by_second"] = bucket_p95(queue_samples)
    if traffic:
        metrics["background_by_second"] = [traffic[i] for i in range(len(traffic))]
    if scenario == "satellite":
        if "outages" in cfg:
            metrics.update(b_during_a_outage_mbps=on_b * BITS / (a1 - a0),
                           a_during_b_outage_mbps=on_a * BITS / (b1 - b0))
        else:
            metrics.update(b_40_43_mbps=on_b * BITS / 3, a_45_48_mbps=on_a * BITS / 3)
        metrics.update(
                       reorder_p95_ms=p95(waits) if waits else None, reorder_p95_by_second=bucket_p95(wait_samples),
                       first_arrival_mbps_by_path=[[n * BITS for n in counts] for counts in arrivals])
    return metrics

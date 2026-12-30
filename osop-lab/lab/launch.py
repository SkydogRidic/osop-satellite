"""Runs in a fresh bwrap network namespace. No database, grades or uploads mounted."""
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading


class EndpointFailure(Exception):
    pass


def drain_diagnostics(stream):
    # Student diagnostics must not block the receiver when the pipe fills.
    first = stream.read(2048)
    if first:
        sys.stderr.buffer.write(first)
    while stream.read(65536):
        pass


def capture(stream, data):
    # Drain even when the log is full. An extra byte signals truncation to the worker.
    room = 256 * 1024 + 1
    while chunk := stream.read1(65536):
        if room:
            data.extend(chunk[:room])
            room -= min(room, len(chunk))


NONE = (1 << 64) - 1
JS_LIMIT = 1 << 53


def records(stream, width, limit, offset=0):
    """Read only complete, bounded rows from an untrusted endpoint."""
    row = struct.Struct(f"={width}Q")
    stream.seek(offset)
    data = stream.read(row.size * limit)
    return row.iter_unpack(data[:len(data) // row.size * row.size])


def sender_samples(stats, paths, limit_ms):
    stats.seek(8)
    if stats.read(8) != b"OSOPDAT2":
        if os.getenv("LAB_PRACTICE"):
            for t, kind, seq, cwnd, flight, rtt, rto, sent in records(stats, 8, 256, 8):
                if kind < 3 and t <= limit_ms and max(seq, cwnd, flight, rtt, rto, sent) < JS_LIMIT:
                    yield dict(ms=t, event=("send", "ack", "retry")[kind], seq=seq,
                               cwnd=cwnd, flight=flight, rtt=rtt or None, rto=rto, sent=sent)
        return
    for t, kind, seq, path, sent, cumulative, sack, pending, *values in records(stats, 18, 1536 + 912 + 400, 16):
        if (t > limit_ms or kind > 3 or path >= paths or max(sent, pending, *values) >= JS_LIMIT
                or (seq != NONE and seq >= JS_LIMIT) or (cumulative != NONE and cumulative >= JS_LIMIT)):
            continue
        states = []
        for i in range(paths):
            cwnd, flight, rtt, rto, available = values[i*5:i*5+5]
            if available > 1 or not cwnd:
                break
            states.append(dict(cwnd=cwnd, flight=flight, rtt=rtt or None, rto=rto, available=bool(available)))
        if len(states) != paths:
            continue
        sample = dict(ms=t, event=("send", "ack", "retry", "timeout")[kind], seq=None if seq == NONE else seq,
                      path=path, sent=sent, pending=pending, **states[path])
        if paths == 2:
            sample["other"] = states[1 - path]
        if kind == 1:
            sample.update(cumulative=None if cumulative == NONE else cumulative, sack=f"0x{sack:016x}")
        yield sample


def receiver_samples(stream, paths, limit_ms):
    for t, seq, path, size, cumulative, sack, delivered, buffered, duplicate in records(stream, 9, 1664):
        if (t > limit_ms or path >= paths or max(seq, delivered, size) >= JS_LIMIT or max(buffered, duplicate) > 1
                or (cumulative != NONE and cumulative >= JS_LIMIT - 1)):
            continue
        event = "duplicate" if duplicate else "buffer" if buffered else "deliver" if delivered else "skip"
        yield dict(ms=t, seq=seq, path=path, cache=size, expected=0 if cumulative == NONE else cumulative + 1,
                   sack=f"0x{sack:016x}", delivered=delivered, event=event)


def main():
    count, event_fd, debug_fd, *args = sys.argv[1:]
    for i in range(int(count)):
        os.environ[f"SENDER_PATH_{i}_PORT"] = str(24801 + i)
    os.environ["SENDER_PATH_COUNT"] = count
    relay = receiver = sender = reorder = None
    diagnostics = None
    streams, readers = {}, []
    stats = tempfile.TemporaryFile()
    buffer_stats = tempfile.TemporaryFile()

    def student_program(name, cmd, **kwargs):
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)
        streams[name] = bytearray()
        reader = threading.Thread(target=capture, args=(proc.stdout, streams[name]), daemon=True)
        reader.start()
        readers.append(reader)
        return proc

    try:
        relay = subprocess.Popen(["/relay", *args], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        if relay.stderr.readline().strip() != b"ready":
            raise RuntimeError("link initialization failed")
        local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with local, remote:
            env = {**os.environ, "RECEIVER_EVENT_FD": event_fd}
            fds = [int(event_fd)]
            if os.path.isfile("/reorder-worker"):  # local --binaries can use an integrated receiver
                worker_env = {**os.environ, "LAB_REORDER_FD": str(remote.fileno())}
                worker_fds = [remote.fileno()]
                if os.getenv("LAB_ENDPOINT_SAMPLES"):
                    worker_env["LAB_BUFFER_FD"] = str(buffer_stats.fileno())
                    worker_fds.append(buffer_stats.fileno())
                reorder = student_program("reorder", ["/reorder-worker"], pass_fds=worker_fds, env=worker_env)
                env["LAB_REORDER_FD"] = str(local.fileno())
                fds.append(local.fileno())
            receiver = subprocess.Popen(["/receiver", "24800"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        pass_fds=fds, env=env)
        if not receiver.stderr.readline().startswith(b"Listening on "):
            raise RuntimeError("receiver initialization failed")
        diagnostics = threading.Thread(target=drain_diagnostics, args=(receiver.stderr,), daemon=True)
        diagnostics.start()
        sender = student_program("sender", ["/sender", "::1", "24801"], pass_fds=(stats.fileno(),),
                                 env={**os.environ, "LAB_TIMEOUT_FD": str(stats.fileno())})
        status = relay.stderr.readline().strip()
        if status in (b"no data within 5 s", b"invalid packet", b"invalid data", b"invalid ACK"):
            raise EndpointFailure(status.decode())
        if status != b"done":
            raise RuntimeError("link test aborted: " + status.decode(errors="replace"))
        for name, proc in (("sender", sender), ("reorder", reorder), ("receiver", receiver)):
            if proc is None:
                continue
            code = proc.poll()
            if code in (-9, -25):
                raise RuntimeError(f"{name} killed by resource or file limit")
            if code is not None:
                raise EndpointFailure(f"{name} exited early ({code})")
        sender.terminate()
        if sender.wait(timeout=2) != -15:
            raise RuntimeError("unexpected sender exit")
        receiver.terminate()
        try:
            code = receiver.wait(timeout=2)
        except subprocess.TimeoutExpired as exc:
            raise EndpointFailure("receiver did not finish processing packets") from exc
        if code != 0:
            raise RuntimeError("receiver could not finalize events")
        relay.stdin.close()
        if relay.wait(timeout=2) != 0:
            raise RuntimeError("link shutdown failed")
    finally:
        for proc in (sender, receiver, reorder, relay):
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                if proc is receiver and diagnostics is not None:
                    diagnostics.join(timeout=1)
                elif proc.stderr:
                    sys.stderr.buffer.write(proc.stderr.read(2048))
        for reader in readers:
            reader.join(timeout=1)
        debug = {name: data.decode("utf-8", errors="replace") for name, data in streams.items()}
        stats.seek(0)
        counter = stats.read(8)
        if len(counter) == 8:
            debug["timeouts"] = int.from_bytes(counter, sys.byteorder)
        if os.getenv("LAB_ENDPOINT_SAMPLES") and count in ("1", "2"):
            bounds = int(count), int(args[0]) * 1000
            debug["samples"] = list(sender_samples(stats, *bounds))
            debug["receiver_samples"] = list(receiver_samples(buffer_stats, *bounds))
        stats.close()
        buffer_stats.close()
        with os.fdopen(int(debug_fd), "w", encoding="utf-8") as out:
            json.dump(debug, out, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except EndpointFailure as exc:
        print(f"endpoint failure: {exc}", file=sys.stderr)
        sys.exit(42)

"""Linux. Compile the real endpoints and exercise sender state and receiver ACKs on ::1."""
from pathlib import Path
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile

TESTS = Path(__file__).resolve().parent
PROJECT = TESTS.parent if (TESTS.parent / "Lab.mk").is_file() else TESTS.parent / "backend/project_template/project"
NONE = (1 << 64) - 1
HEADER = struct.Struct("!12Q")


def check_receiver(work, skip=False):
    source = (work / "datagrump/packet_info.hh").read_text()
    limit = int(re.search(r"MAX_REORDER_DISTANCE = (\d+)", source)[1])
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as client:
        client.settimeout(2)
        with subprocess.Popen([work / "receiver", "0"], env={**os.environ, "RECEIVER_EVENTS": "1"},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as receiver:
            try:
                address = receiver.stderr.readline().strip()
                port = int(address.rsplit(":", 1)[1])
                assert receiver.stdout.readline().strip() == "ready"
                client.connect(("::1", port))

                def exchange(seq, tx, resume=0):
                    data = HEADER.pack(0x4F54524855425531, 1, 1, seq, tx, 1, 100 + tx, NONE, NONE, NONE, NONE, 0)
                    client.send(data + b"x" * (1500 - HEADER.size))
                    fields = HEADER.unpack(client.recv(1500))
                    assert fields[2] == 2 and fields[4:6] == (tx, 1)
                    assert fields[8] == 100 + tx and fields[9] != NONE
                    assert fields[10] == (resume << 16) + 1404
                    return fields[3], fields[7], fields[11]

                if skip:
                    assert exchange(0, 0) == (0, 0, 0)
                    assert exchange(2, 1) == (2, 0, 2)
                    assert exchange(3, 2, 2) == (3, 3, 0)
                    assert exchange(1, 3, 2) == (NONE, 3, 0)
                    assert exchange(4, 4, 2) == (4, 4, 0)
                else:
                    assert exchange(1, 0) == (1, NONE, 2)
                    assert exchange(limit + 1, 1) == (NONE, NONE, 2)
                    assert exchange(0, 2) == (0, 1, 0)
                    assert exchange(1, 3) == (1, 1, 0)
                    assert exchange(limit + 1, 4) == (limit + 1, 1, 0)
            finally:
                receiver.terminate()
                output, errors = receiver.communicate(timeout=3)
            assert receiver.returncode == 0, errors
            expected = ["0", "2", "3", "4"] if skip else ["0", "1"]
            assert [line.split()[2] for line in output.splitlines() if line.startswith("D ")] == expected
            print("PASS receiver gap skip, late copy and persistent ACK" if skip else
                  "PASS receiver gap fill, attempt timestamps, duplicate and refusal without false ACK")


def main():
    with tempfile.TemporaryDirectory(prefix="transport-test-") as tmp:
        work = Path(tmp)
        for folder in ("datagrump", "src"):
            (work / folder).mkdir()
            for file in (PROJECT / folder).iterdir():
                if file.suffix in (".cc", ".hh"):
                    shutil.copy(file, work / folder)
        shutil.copy(PROJECT / "Lab.mk", work)
        subprocess.run(["make", "-sf", "Lab.mk", "-j2", "all"], cwd=work, check=True)
        # White-box access is restricted to this test binary. Keep the production build unchanged.
        objects = [p for p in work.glob("*/*.o") if p.stem not in ("sender", "receiver", "timestamp")]
        for test in ("protocol_module_test", "satellite_module_test", "sender_state_test"):
            extra = ["-fno-access-control"] if test == "sender_state_test" else ["src/timestamp.o"]
            subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror=return-type", "-pedantic",
                            "-Isrc", "-Idatagrump", *extra, TESTS / (test + ".cc"),
                            *objects, "-o", test], cwd=work, check=True)
            subprocess.run([work / test], cwd=work, timeout=10, check=True)
        check_receiver(work)
        reorder = work / "datagrump/reorder.cc"
        reorder.write_text(reorder.read_text().replace("SKIP_AFTER_BUFFERED = 0;", "SKIP_AFTER_BUFFERED = 2;"))
        subprocess.run(["make", "-sf", "Lab.mk", "-j2", "receiver"], cwd=work, check=True)
        check_receiver(work, skip=True)


if __name__ == "__main__":
    main()

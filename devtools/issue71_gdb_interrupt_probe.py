#!/usr/bin/env python3
"""Bounded SIGINT/continue/detach experiment with a disposable QEMU sleep.

Run as root on the isolated TestVM. Does not attach to phnixIot4G or use its
GDB port, firmware, state or namespace. Results are evidence, not a bypass.
"""
import argparse
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs", default="/opt/phnix-lab/rootfs", type=Path)
    parser.add_argument("--gdb", default="/opt/foxair-fake-adb/gdb-multiarch.real")
    parser.add_argument("--port", type=int, default=12355)
    parser.add_argument("--mode", choices=("busy", "sleep"), default="busy")
    parser.add_argument("--reset-sigint", action="store_true", help="compare a child with SIGINT explicitly reset")
    parser.add_argument("--target-sigtrap", action="store_true", help="compare QEMU SIGTRAP debugger stop (never passed to guest)")
    parser.add_argument("--mi", action="store_true", help="compare explicit asynchronous MI interrupt/detach")
    parser.add_argument("--target-sigint", action="store_true", help="QEMU fixture only: interrupt the known disposable target")
    args = parser.parse_args()
    if not (args.rootfs / "data/phnixIot4G.tls-lab").is_file():
        raise SystemExit("Isolated QEMU fixture required")
    with tempfile.TemporaryDirectory(prefix="issue71-gdb-") as temp:
        root = Path(temp)
        ready, resumed = root / "ready", root / "after-continue"
        commands = root / "probe.gdb"
        commands.write_text(f"""set architecture arm
set pagination off
set confirm off
handle SIGINT stop print nopass
target remote 127.0.0.1:{args.port}
shell touch {ready}
continue
shell touch {resumed}
detach
quit
""")
        with (root / "qemu.log").open("w+") as qlog, (root / "gdb.log").open("w+") as glog:
            guest_args = ["sleep", "60"] if args.mode == "sleep" else ["sh", "-c", "while :; do :; done"]
            guest = subprocess.Popen(["chroot", str(args.rootfs), "/usr/bin/qemu-arm-static",
                "-g", str(args.port), "-L", "/", "/bin/busybox", *guest_args], stdout=qlog, stderr=qlog)
            debugger = None
            try:
                time.sleep(.3)
                argv = [args.gdb, "-q", "--interpreter=mi2"] if args.mi else [args.gdb, "-q", "-batch", "-x", str(commands)]
                debugger = subprocess.Popen(argv, stdin=subprocess.PIPE if args.mi else None, text=True, stdout=glog, stderr=glog,
                    preexec_fn=(lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)) if args.reset_sigint else None)
                if args.mi:
                    def send(line):
                        debugger.stdin.write(line + "\n")
                        debugger.stdin.flush()

                    def wait_for(needle, offset=0):
                        deadline = time.monotonic() + 8
                        while debugger.poll() is None and time.monotonic() < deadline:
                            text = (root / "gdb.log").read_text()
                            if needle in text[offset:]:
                                return
                            time.sleep(.1)
                        raise RuntimeError("MI response missing: " + needle)

                    send("1-gdb-set mi-async on"); wait_for("1^done")
                    send(f"2-target-select remote 127.0.0.1:{args.port}"); wait_for("2^connected")
                    send("3-exec-continue"); wait_for("3^running")
                    time.sleep(.5)
                    offset = len((root / "gdb.log").read_text())
                    send("4-exec-interrupt --all")
                    if args.target_sigint or args.target_sigtrap:
                        guest.send_signal(signal.SIGTRAP if args.target_sigtrap else signal.SIGINT)
                    wait_for("*stopped", offset)
                    send("5-target-detach"); wait_for("5^done")
                    resumed.touch()
                    send("6-gdb-exit")
                    debugger.wait(timeout=5)
                    glog.seek(0)
                    print(json.dumps(dict(gdb_exit=debugger.returncode, continuation_executed=True,
                        target_alive_after_detach=guest.poll() is None, mi=True, gdb_tail=glog.read()[-6000:]), indent=2))
                    return 0
                deadline = time.monotonic() + 8
                while not ready.exists() and debugger.poll() is None and time.monotonic() < deadline:
                    time.sleep(.1)
                if not ready.exists():
                    raise RuntimeError("Disposable target never attached")
                time.sleep(.5)
                signal_status = [line for line in Path(f"/proc/{debugger.pid}/status").read_text().splitlines() if line.startswith(("SigIgn:", "SigCgt:"))]
                debugger.send_signal(signal.SIGINT)
                if args.target_sigint or args.target_sigtrap:
                    guest.send_signal(signal.SIGTRAP if args.target_sigtrap else signal.SIGINT)
                try:
                    debugger.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    pass
                glog.flush()
                glog.seek(0)
                report = dict(gdb_exit=debugger.poll(), continuation_executed=resumed.exists(),
                              target_alive_after_detach=guest.poll() is None,
                              signal_status=signal_status, reset_sigint=args.reset_sigint, mode=args.mode,
                              gdb_tail=glog.read()[-6000:])
                print(json.dumps(report, indent=2), flush=True)
                return 0 if report["gdb_exit"] == 0 and report["continuation_executed"] and report["target_alive_after_detach"] else 1
            except Exception as error:
                print(json.dumps(dict(error=str(error), gdb_tail=(root / "gdb.log").read_text()[-6000:])), flush=True)
                return 1
            finally:
                for child in (debugger, guest):
                    if child is not None and child.poll() is None:
                        child.terminate()
                        try:
                            child.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=3)


if __name__ == "__main__":
    raise SystemExit(main())

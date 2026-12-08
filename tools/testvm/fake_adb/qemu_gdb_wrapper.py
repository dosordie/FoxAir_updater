#!/usr/bin/env python3
"""Apply QEMU-only breakpoint semantics before invoking real gdb-multiarch."""

import os
from pathlib import Path
import signal
import subprocess
import sys


REAL_GDB = Path("/opt/foxair-fake-adb/gdb-multiarch.real")


def qemu_identity(pid, proc=Path("/proc")):
    try:
        if not (proc / str(pid) / "exe").readlink().name.startswith("qemu-arm"):
            return None
        command = (proc / str(pid) / "cmdline").read_bytes().replace(b"\0", b" ")
        if b"qemu-arm" not in command or b"phnixIot4G.tls-lab" not in command or b"-g 12345" not in command:
            return None
        return (proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owns_gdb_socket(pid, proc=Path("/proc")):
    try:
        inodes = {fd.readlink().as_posix().removeprefix("socket:[").removesuffix("]")
                  for fd in (proc / str(pid) / "fd").iterdir() if fd.is_symlink()}
        for line in (proc / str(pid) / "net/tcp").read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 9 and fields[2].upper() == "0100007F:3039" and fields[3] == "01" and fields[9] in inodes:
                return True
    except OSError:
        pass
    return False


def run_with_lab_interrupt_bridge(text):
    # qemu-user's TCP stub did not act on GDB's remote Ctrl-C in the disposable
    # probe. Model that debugger stop at the emulator boundary, never by
    # changing the PHNIX production hook or signalling a physical service.
    if not Path("/data/phnixIot4G.tls-lab").is_file() or "target remote 127.0.0.1:12345" not in text:
        return None
    if ("detach-request.gdb" not in text and "&board_softcode_ver_handle" not in text
            and "FOXAIR_C544_PROBE" not in text):
        return None
    candidates = [(int(p.name), qemu_identity(int(p.name))) for p in Path("/proc").glob("[0-9]*")]
    candidates = [(pid, identity) for pid, identity in candidates if identity is not None]
    if len(candidates) != 1:
        raise RuntimeError("QEMU interrupt bridge requires one pinned lab target")
    target, identity = candidates[0]
    child = subprocess.Popen([str(REAL_GDB), *sys.argv[1:]])

    def forward(signum, _frame):
        if child.poll() is not None:
            return
        connected = owns_gdb_socket(child.pid)
        child.send_signal(signum)
        if signum == signal.SIGINT and connected and qemu_identity(target) == identity:
            # SIGTRAP is a debugger stop with nopass default, not an inferior
            # termination. Proven with an independent disposable ARM guest.
            os.kill(target, signal.SIGTRAP)
            print(f"FOXAIR_QEMU_INTERRUPT_BRIDGE target={target} debugger={child.pid}", file=sys.stderr, flush=True)

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, forward)
    return child.wait()


def patch_script(text: str) -> tuple[str, bool]:
    """Use hardware breakpoints only for the QEMU parser handoff points."""
    if (
        "file /data/phnixIot4G" not in text
        or "target remote 127.0.0.1:12345" not in text
        or "PHNIX yield pc=" not in text
    ):
        return text, False
    # QEMU's remote stub becomes unstable when GDB disables the currently hit
    # persistent hardware breakpoint from inside its own command list.  Make
    # the yield stop a one-shot hardware breakpoint instead; GDB removes it as
    # part of the stop event before the parser hand-off continues.
    patched = text
    for yield_site, receive_site in (("0x1fe40", "0x1ba04"), ("0x1f44c", "0x1b434")):
        patched = patched.replace(f"break *{yield_site}", f"thbreak *{yield_site}", 1)
        patched = patched.replace(f"break *{receive_site}", f"hbreak *{receive_site}", 1)
    patched = patched.replace("  disable 1\n  set $return_pc = $pc", "  set $return_pc = $pc", 1)
    # The proven Work-QEMU script deliberately operates on absolute
    # addresses without loading the ARM ELF into host GDB.  Loading it is not
    # required for this hook and makes GDB 16.3 internally crash while qemu
    # reports the service's many fork/exec events during parser continuation.
    patched = patched.replace("file /data/phnixIot4G\n", "", 1)
    # system(3) is handled from process start by the VM-only ARM preload shim.
    # No system@plt breakpoint is needed here; keeping that former workaround
    # would stop the remote target before C350.  Production hook semantics and
    # its original C357/C5A8 breakpoint numbering therefore remain intact.
    return patched, patched != text


def main() -> int:
    if not REAL_GDB.is_file():
        print(f"QEMU gdb wrapper: real debugger missing: {REAL_GDB}", file=sys.stderr)
        return 127
    try:
        index = sys.argv.index("-x")
        script = Path(sys.argv[index + 1])
    except (ValueError, IndexError):
        script = None
    original = ""
    if script is not None:
        try:
            original = script.read_text(encoding="utf-8")
            patched, changed = patch_script(original)
            if changed:
                script.write_text(patched, encoding="utf-8")
                print("FOXAIR_QEMU_GDB_HARDWARE_HANDOFF enabled", file=sys.stderr)
        except OSError as exc:
            print(f"QEMU gdb wrapper: cannot patch {script}: {exc}", file=sys.stderr)
            return 126
    result = run_with_lab_interrupt_bridge(original)
    if result is not None:
        return result
    os.execv(str(REAL_GDB), [str(REAL_GDB), *sys.argv[1:]])
    return 127


if __name__ == "__main__":
    raise SystemExit(main())

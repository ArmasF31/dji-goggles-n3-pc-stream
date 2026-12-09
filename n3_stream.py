#!/usr/bin/env python3
"""Low-latency Windows PC desktop / FPV simulator streamer for DJI Goggles N3 (TCP 5572).

Optimizations over naive streaming:
  - BufferedReader.read1() returns immediately on every FFmpeg pipe write (no 64 KB stall)
  - FFmpeg -stats_enc_post SGLAU sizes cut each frame the instant it finishes encoding
    (eliminates waiting 16.7 ms for the next frame's AUD)
  - ddagrab crops in DXGI before hwdownload (or zero-copy D3D11 with --aspect 1080p)
  - VBR with 1M VBV buffer avoids CBR filler bloat over USB RNDIS
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from n3_hud import BatteryHud, compute_hud_rect

BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
if not (BASE_DIR / "tools").exists() and (BASE_DIR.parent / "tools").exists():
    BASE_DIR = BASE_DIR.parent

ADB_EXE = str(BASE_DIR / "tools/platform-tools/adb.exe")
PY32_EXE = str(BASE_DIR / "tools/py32/py/python.exe")
DUML_DIR = str(BASE_DIR / "OpenDJI/tools/duml")
FFMPEG_DEFAULT = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/ffmpeg.exe"
MAX_AU = 1024 * 1024  # pc_omx.c PC_OMX_MAX_AU
_SIZE_RE = re.compile(r"^SGLAU\s+\d+\s+(\d+)\s*$")
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clean_sub_env(for_py32: bool = True) -> dict[str, str]:
    """Strip PyInstaller _MEI / Python env vars before launching child processes."""
    env = os.environ.copy()
    for k in list(env):
        if k.startswith(("_PYI_", "_MEIPASS")):
            env.pop(k, None)
        elif for_py32 and k in ("PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY"):
            env.pop(k, None)
    if "PATH" in env:
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if "_MEI" not in p)
    return env


def find_ffmpeg(explicit: str | None) -> str:
    if explicit:
        return explicit
    local_ff = BASE_DIR / "ffmpeg.exe"
    if local_ff.exists():
        return str(local_ff)
    if FFMPEG_DEFAULT.exists():
        return str(FFMPEG_DEFAULT)
    return "ffmpeg"


def primary_screen_size() -> tuple[int, int]:
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def _start_code(data: bytes | bytearray, i: int) -> int:
    if data[i:i + 4] == b"\x00\x00\x00\x01":
        return 4
    if data[i:i + 3] == b"\x00\x00\x01":
        return 3
    return 0


def split_aus(buf: bytearray) -> tuple[list[bytes], bytearray]:
    """Fallback Annex-B AUD (NAL type 9) splitter if SGLAU sizes aren't ready."""
    aud: list[int] = []
    i = 0
    n = len(buf)
    while i + 3 <= n:
        sc = _start_code(buf, i)
        if sc:
            if i + sc < n and (buf[i + sc] & 0x1F) == 9:
                aud.append(i)
            i += sc
        else:
            i += 1
    if len(aud) < 2:
        return [], buf
    aus = [bytes(buf[aud[k]:aud[k + 1]]) for k in range(len(aud) - 1)]
    del buf[:aud[-1]]
    return aus, buf


def adb_run(*args: str, check: bool = True, timeout: float = 12.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [ADB_EXE, *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
        creationflags=_NO_WIN,
    )


def win_rce_cmd(cmd_str: str, wait_s: float = 1.5) -> str:
    """Send a single blackbox 19/31 RCE command directly on Windows via py32 + libusb-win32."""
    if len(cmd_str.encode()) > 250:
        raise ValueError(f"RCE command exceeds 250 bytes ({len(cmd_str.encode())})")
    seq = 0x1000 + (int(time.monotonic() * 1000) & 0x6FFF)
    script = (
        "import sys, time\n"
        f"sys.path.insert(0, {DUML_DIR!r})\n"
        "from duml.client import DumlClient\n"
        "from duml.transport import UsbTransport, TransportError\n"
        f"s = {cmd_str!r}.encode()\n"
        "pl = bytes([0x01, 0x02, 0x00, len(s) & 0xFF]) + s + b'\\x00'\n"
        "t = UsbTransport.find()\n"
        "try:\n"
        f"    c = DumlClient(t, source=0x0A, seq={seq})\n"
        "    req = c.send(0x5D, 0x19, 0x31, pl, cmd_type=0x40)\n"
        f"    end = time.monotonic() + {wait_s!r}\n"
        "    reps = []\n"
        "    while time.monotonic() < end:\n"
        "        try:\n"
        "            got = c.drain(0.08)\n"
        "        except TransportError as exc:\n"
        "            if 'timeout' in str(exc).lower():\n"
        "                continue\n"
        "            break\n"
        "        reps = [f for f in got if f.seq == req.seq and (f.cmd_set, f.cmd_id) == (0x19, 0x31)]\n"
        "        if reps:\n"
        "            break\n"
        "    print(reps[0].payload.hex() if reps else 'silent')\n"
        "finally:\n"
        "    t.close()\n"
    )
    r = subprocess.run(
        [PY32_EXE, "-c", script],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=6.0, check=False, env=clean_sub_env(True), creationflags=_NO_WIN,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Windows RCE failed: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout.strip()


def start_battery_poller(interval_s: float = 2.0):
    """Background py32 helper polling M7 host 0x1902 (DUML 0x59 cmd 0x0d/0x1a)."""
    script = (
        "import sys, time\n"
        f"sys.path.insert(0, {DUML_DIR!r})\n"
        "from duml.transport import UsbTransport, TransportError\n"
        "from duml.client import DumlClient\n"
        "t = None\n"
        "try:\n"
        "    while True:\n"
        "        try:\n"
        "            if t is None:\n"
        "                t = UsbTransport.find()\n"
        "                c = DumlClient(t)\n"
        "            r = c.request(0x59, 0x0d, 0x1a, b'\\x00', timeout=0.5)\n"
        "            p = r.payload\n"
        "            if len(p) >= 6:\n"
        "                pct = p[0]\n"
        "                mv = int.from_bytes(p[1:3], 'little')\n"
        "                chg = p[42] if len(p) > 42 else p[5]\n"
        "                print(f'{pct} {mv} {chg}', flush=True)\n"
        "        except Exception:\n"
        "            try:\n"
        "                if t is not None: t.close()\n"
        "            except Exception: pass\n"
        "            t = None\n"
        f"        time.sleep({interval_s!r})\n"
        "except KeyboardInterrupt:\n"
        "    pass\n"
        "finally:\n"
        "    if t is not None:\n"
        "        try: t.close()\n"
        "        except Exception: pass\n"
    )
    return subprocess.Popen(
        [PY32_EXE, "-u", "-c", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=clean_sub_env(True),
        creationflags=_NO_WIN,
    )


def ensure_goggles_ready(host: str, port: int) -> socket.socket:
    """Ensure mod_pc_display is listening on TCP 5572 and return the live socket."""
    if host == "127.0.0.1":
        devs = adb_run("devices", check=False).stdout
        if "\tdevice" not in devs:
            raise RuntimeError("ADB offline and --host 127.0.0.1 requested; use default 192.168.60.2.")
        adb_run("forward", f"tcp:{port}", f"tcp:{port}")

    def try_connect(timeout_s: float = 0.35) -> socket.socket | None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout_s)
        try:
            s.connect((host, port))
            s.settimeout(5.0)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return s
        except OSError:
            s.close()
            return None

    sock = try_connect(0.35)
    if sock is not None:
        print(f"Goggles N3 receiver ready ({host}:{port}).")
        return sock

    print("Starting OpenDJI pc-display receiver on Goggles N3...")
    win_rce_cmd(
        "foo;setprop dji.glasses_service 0;killall dji_glasses 2>/dev/null;"
        "rm -f /data/local/tmp/odji/pc-display.log /data/local/tmp/odji/pc-display.lock "
        "/data/local/tmp/odji/pc-display-arm",
        wait_s=0.6,
    )
    time.sleep(1.0)
    rc = win_rce_cmd(
        "foo;LD_PRELOAD=/vendor/display_hook.so:/vendor/pc_display.so "
        "ODJI_PC_DISPLAY_AUTOSTART=1 ODJI_PC_DISPLAY_OMX=1 ODJI_PC_DISPLAY_RELEASE=1 "
        "ODJI_PC_DISPLAY_ARM=1 setsid /system/bin/dji_glasses -g -f >/dev/null 2>&1 </dev/null &",
        wait_s=1.0,
    )
    if rc not in ("00", "e8", "silent"):
        raise RuntimeError(f"Unexpected RCE reply launching dji_glasses: {rc}")
    time.sleep(2.6)
    win_rce_cmd("foo;touch /data/local/tmp/odji/pc-display-arm", wait_s=0.6)

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        sock = try_connect(0.3)
        if sock is not None:
            print(f"Goggles N3 receiver ready ({host}:{port}).")
            return sock
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for Goggles N3 receiver on {host}:{port}.")


def build_ffmpeg_cmd(args: argparse.Namespace, ffmpeg: str, grabber: str, remaining: float) -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    sw, sh = primary_screen_size()

    if args.source == "test":
        cmd += ["-re", "-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate={args.fps}", "-vf", "format=nv12"]
    elif grabber == "gdigrab":
        crop_expr = "crop=min(iw\\,trunc(ih*16/9/2)*2):ih," if args.aspect == "16:9" else ""
        cmd += [
            "-f", "gdigrab", "-framerate", str(args.fps), "-draw_mouse", "1", "-i", "desktop",
            "-vf",
            f"{crop_expr}scale=1920:1080:force_original_aspect_ratio=decrease:flags=bilinear:"
            "out_color_matrix=bt709:out_range=limited,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=nv12,"
            "setparams=color_primaries=bt709:color_trc=bt709",
        ]
    elif args.aspect == "1080p" or (sw == 1920 and sh == 1080):
        # True zero-copy D3D11 -> NVENC (no PCIe download, no CPU scaling)
        ox = max(0, (sw - 1920) // 2)
        oy = max(0, (sh - 1080) // 2)
        cmd += [
            "-filter_complex",
            f"ddagrab=output_idx={args.monitor}:framerate={args.fps}:draw_mouse=1:"
            f"video_size=1920x1080:offset_x={ox}:offset_y={oy},null[v]",
            "-map", "[v]",
            "-fps_mode", "vfr",
        ]
    elif args.aspect == "16:9":
        cw = min(sw, (sh * 16 // 9) & ~1)
        ox = max(0, (sw - cw) // 2)
        dda_crop = f":video_size={cw}x{sh}:offset_x={ox}:offset_y=0" if cw < sw else ""
        need_scale = (cw != 1920 or sh != 1080)
        tail = (
            "scale=1920:1080:flags=bilinear:out_color_matrix=bt709:out_range=limited,"
            if need_scale else ""
        )
        cmd += [
            "-filter_complex",
            f"ddagrab=output_idx={args.monitor}:framerate={args.fps}:draw_mouse=1{dda_crop},"
            f"hwdownload,format=bgra,{tail}format=nv12,"
            "setparams=color_primaries=bt709:color_trc=bt709[v]",
            "-map", "[v]",
            "-fps_mode", "vfr",
        ]
    else:
        cmd += [
            "-filter_complex",
            f"ddagrab=output_idx={args.monitor}:framerate={args.fps}:draw_mouse=1,"
            "hwdownload,format=bgra,"
            "scale=1920:1080:force_original_aspect_ratio=decrease:flags=bilinear:"
            "out_color_matrix=bt709:out_range=limited,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=nv12,"
            "setparams=color_primaries=bt709:color_trc=bt709[v]",
            "-map", "[v]",
            "-fps_mode", "vfr",
        ]

    cmd += ["-an"]
    if args.encoder == "libx264":
        cmd += [
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-b:v", args.bitrate, "-maxrate", args.maxrate, "-bufsize", "1M",
            "-x264-params", f"aud=1:repeat-headers=1:keyint={args.fps}:min-keyint={args.fps}:scenecut=0",
        ]
    else:
        cmd += [
            "-c:v", "h264_nvenc", "-profile:v", "main", "-preset", "p1", "-tune", "ull",
            "-zerolatency", "1", "-rc", "vbr", "-b:v", args.bitrate, "-maxrate", args.maxrate,
            "-bufsize", "1M", "-g", str(args.fps), "-bf", "0", "-aud", "1", "-forced-idr", "1",
        ]
    cmd += [
        "-stats_enc_post", "pipe:2",
        "-stats_enc_post_fmt", "SGLAU {n} {size}",
        "-flush_packets", "1",
    ]
    if remaining > 0:
        cmd += ["-t", f"{remaining:.2f}"]
    cmd += ["-f", "h264", "pipe:1"]
    return cmd


def start_capture(args: argparse.Namespace, ff: str, remaining: float):
    grabbers = ["test"] if args.source == "test" else ([args.capture] if args.capture != "auto" else ["ddagrab", "gdigrab"])
    last_err = ""
    for g in grabbers:
        cmd = build_ffmpeg_cmd(args, ff, g, remaining)
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=clean_sub_env(False), creationflags=_NO_WIN,
        )
        assert proc.stdout is not None and proc.stderr is not None

        sizes: collections.deque[int] = collections.deque()
        size_lock = threading.Lock()
        err_lines: list[str] = []

        def stderr_reader(pipe=proc.stderr, q=sizes, lk=size_lock, errs=err_lines) -> None:
            for raw in pipe:
                line = raw.decode(errors="replace").strip()
                m = _SIZE_RE.match(line)
                if m:
                    with lk:
                        q.append(int(m.group(1)))
                elif line:
                    errs.append(line)

        th = threading.Thread(target=stderr_reader, daemon=True)
        th.start()

        buf = bytearray()
        first_aus: list[bytes] = []
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            buf += chunk
            with size_lock:
                while sizes and len(buf) >= sizes[0]:
                    sz = sizes.popleft()
                    first_aus.append(bytes(buf[:sz]))
                    del buf[:sz]
            if first_aus:
                return proc, first_aus, buf, sizes, size_lock, g

        proc.wait()
        th.join(timeout=1)
        last_err = f"{g} failed (rc={proc.returncode}): {' | '.join(err_lines[-4:])}"
        print(f"Capture fallback: {last_err}", file=sys.stderr)
    raise RuntimeError(last_err or "No capture backend produced frames.")


def read_soc_temp_c(host: str, port: int = 5573, timeout_s: float = 0.5) -> int | None:
    """Query max SoC die temperature (C) from mod_pc_display TCP 5573."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout_s)
    try:
        s.connect((host, port))
        raw = s.recv(64).decode(errors="ignore").strip()
        if raw:
            mc = int(raw.splitlines()[0])
            if mc > 0:
                return round(mc / 1000.0)
    except (OSError, ValueError):
        return None
    finally:
        s.close()
    return None


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    stop_requested = threading.Event()
    if hasattr(signal, "SIGBREAK"):
        def _sigbreak(_sig, _frame) -> None:
            stop_requested.set()
        signal.signal(signal.SIGBREAK, _sigbreak)
    ap = argparse.ArgumentParser(description="Low-latency stream Windows screen/simulator to DJI Goggles N3")
    ap.add_argument("--source", choices=["screen", "test"], default="screen")
    ap.add_argument("--capture", choices=["auto", "ddagrab", "gdigrab"], default="auto")
    ap.add_argument("--aspect", choices=["16:9", "1080p", "fit"], default="16:9",
                    help="16:9 center-crop, 1080p zero-copy center crop, or fit full screen")
    ap.add_argument("--monitor", type=int, default=0, help="Monitor index for ddagrab (default 0)")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--bitrate", default="16M")
    ap.add_argument("--maxrate", default="24M")
    ap.add_argument("--encoder", choices=["nvenc", "libx264"], default="nvenc")
    ap.add_argument("--duration", type=float, default=0, help="Seconds to stream (0 = until Ctrl+C)")
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--host", default="192.168.60.2", help="Goggles RNDIS IP (default 192.168.60.2)")
    ap.add_argument("--port", type=int, default=5572)
    ap.add_argument("--no-setup", action="store_true", help="Assume goggles receiver already up")
    ap.add_argument("--no-battery", action="store_true", help="Disable live battery HUD overlay")
    args = ap.parse_args(argv)

    if sys.stdin is not None and not sys.stdin.isatty():
        def _stdin_stop() -> None:
            try:
                for raw in sys.stdin:
                    if raw.strip().upper() == "STOP":
                        stop_requested.set()
                        break
            except Exception:
                pass
        threading.Thread(target=_stdin_stop, daemon=True).start()

    ff = find_ffmpeg(args.ffmpeg)
    sock = None
    if not args.no_setup:
        sock = ensure_goggles_ready(args.host, args.port)

    bat_proc = None
    hud = None
    stop_tel = threading.Event()
    bat_lock = threading.Lock()
    bat_state: list[int | None] = [None, 0, 0, None]  # pct, mv, chg, cpu_c

    def _push_hud() -> None:
        if hud is not None:
            with bat_lock:
                hud.update(bat_state[0], bat_state[2] or 0, bat_state[3])

    if not args.no_battery:
        if args.source == "screen":
            sw, sh = primary_screen_size()
            hud = BatteryHud(*compute_hud_rect(sw, sh, args.aspect))
        bat_proc = start_battery_poller(2.0)

        def bat_reader() -> None:
            assert bat_proc is not None and bat_proc.stdout is not None
            last_shown = None
            for line in bat_proc.stdout:
                parts = line.strip().split()
                if len(parts) != 3:
                    continue
                try:
                    pct, mv, chg = int(parts[0]), int(parts[1]), int(parts[2])
                except ValueError:
                    continue
                with bat_lock:
                    bat_state[0], bat_state[1], bat_state[2] = pct, mv, chg
                if (pct, chg) != last_shown:
                    _push_hud()
                    last_shown = (pct, chg)

        def temp_reader() -> None:
            last_temp = None
            temp_port = args.port + 1
            while not stop_tel.is_set():
                tc = read_soc_temp_c(args.host, temp_port)
                if tc is not None:
                    with bat_lock:
                        bat_state[3] = tc
                    if tc != last_temp:
                        _push_hud()
                        last_temp = tc
                stop_tel.wait(2.0)

        threading.Thread(target=bat_reader, daemon=True).start()
        threading.Thread(target=temp_reader, daemon=True).start()

    t0 = time.monotonic()
    proc, first_aus, buf, sizes, size_lock, active_grabber = start_capture(args, ff, args.duration)

    try:
        print(
            f"Streaming {args.source} via {active_grabber} ({args.encoder}, {args.aspect}, {args.fps} fps, "
            f"{args.bitrate}) -> {args.host}:{args.port} (Ctrl+C to stop)...",
            flush=True,
        )
        if sock is None:
            sock = socket.create_connection((args.host, args.port), timeout=5)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        if sock is not None:
            sock.close()
        proc.terminate()
        if bat_proc is not None:
            bat_proc.terminate()
            try:
                bat_proc.wait(timeout=2)
            except Exception:
                pass
        if hud is not None:
            hud.close()
        raise

    frames = 0
    total_bytes = 0
    dropped = 0
    t_stream = time.monotonic()
    last_stat = t_stream
    last_frames = 0
    last_bytes = 0

    def send_aus(aus: list[bytes]) -> None:
        nonlocal frames, total_bytes, dropped
        for au in aus:
            if len(au) > MAX_AU:
                dropped += 1
                continue
            sock.sendall(struct.pack("<I", len(au)) + au)
            frames += 1
            total_bytes += len(au)

    try:
        send_aus(first_aus)
        while not stop_requested.is_set():
            assert proc.stdout is not None
            chunk = proc.stdout.read1(65536)
            if stop_requested.is_set():
                break
            if not chunk:
                proc.wait()
                rem = 0.0
                if args.duration > 0:
                    rem = args.duration - (time.monotonic() - t0)
                    if rem <= 0.2:
                        break
                else:
                    print("Capture ended (display mode switch?); restarting capture...", flush=True)
                    proc, aus, buf, sizes, size_lock, active_grabber = start_capture(args, ff, rem)
                    send_aus(aus)
                    continue
                break
            buf += chunk
            ready: list[bytes] = []
            with size_lock:
                while sizes and len(buf) >= sizes[0]:
                    sz = sizes.popleft()
                    ready.append(bytes(buf[:sz]))
                    del buf[:sz]
            if ready:
                send_aus(ready)
            now = time.monotonic()
            if now - last_stat >= 2.0:
                dt = now - last_stat
                fps = (frames - last_frames) / dt
                mbps = ((total_bytes - last_bytes) * 8) / (dt * 1_000_000)
                with bat_lock:
                    bpct, bmv, bcpu = bat_state[0], bat_state[1], bat_state[3]
                bstr = f" | bat {bpct}% ({bmv / 1000:.2f}V)" if bpct is not None else ""
                tstr = f" | cpu {bcpu}\u00b0C" if bcpu is not None else ""
                print(
                    f"  {fps:5.1f} fps | {mbps:5.2f} Mbps | total {frames} frames (dropped={dropped}){bstr}{tstr}",
                    flush=True,
                )
                last_stat = now
                last_frames = frames
                last_bytes = total_bytes
    except KeyboardInterrupt:
        print("\nStopping stream (goggles will restore stock UI)...")
    finally:
        stop_tel.set()
        if hud is not None:
            hud.close()
        if bat_proc is not None:
            try:
                bat_proc.terminate()
                bat_proc.wait(timeout=2)
            except Exception:
                bat_proc.kill()
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        sock.close()

    dt = max(time.monotonic() - t_stream, 1e-6)
    print(f"Done: {frames} frames in {dt:.1f}s ({frames / dt:.1f} fps avg, dropped={dropped}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

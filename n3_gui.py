#!/usr/bin/env python3
"""Simple desktop launcher GUI for DJI Goggles N3 PC streaming."""
from __future__ import annotations

import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from n3_stream import clean_sub_env

BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
if not (BASE_DIR / "tools").exists() and (BASE_DIR.parent / "tools").exists():
    BASE_DIR = BASE_DIR.parent

PYTHON_EXE = sys.executable
STREAM_SCRIPT = str(BASE_DIR / "n3_stream.py")
PY32_EXE = str(BASE_DIR / "tools/py32/py/python.exe")
DUML_DIR = str(BASE_DIR / "OpenDJI/tools/duml")
ADB_EXE = str(BASE_DIR / "tools/platform-tools/adb.exe")
GOGGLES_HOST = "192.168.60.2"

EXPECTED_MODEL = "zv300"
EXPECTED_BUILD = "10.00.59.41"  # DJI Goggles N3 fw 01.00.09.00
EXPECTED_EXT_FW = "01.00.09.00"

_STAT_RE = re.compile(
    r"([\d.]+)\s+fps\s*\|\s*([\d.]+)\s+Mbps\s*\|\s*total\s+\d+\s+frames\s*\(dropped=(\d+)\)"
    r"(?:\s*\|\s*bat\s+(\d+)%\s*\(([\d.]+)V\))?"
    r"(?:\s*\|\s*cpu\s+(\d+).C)?"
)


def probe_goggles(host: str = GOGGLES_HOST) -> dict:
    """Query goggles USB presence, RNDIS link, model/firmware, and battery."""
    info = {
        "usb": False,
        "rndis": False,
        "model": "",
        "build": "",
        "ext_fw": "",
        "fw_ok": False,
        "bat_pct": None,
        "bat_v": None,
        "error": "",
    }

    probe_py = (
        "import json, sys\n"
        f"sys.path.insert(0, {DUML_DIR!r})\n"
        "from duml.transport import UsbTransport\n"
        "from duml.client import DumlClient\n"
        "out = {'usb': False}\n"
        "try:\n"
        "    t = UsbTransport.find()\n"
        "    out['usb'] = True\n"
        "    c = DumlClient(t)\n"
        "    try:\n"
        "        r = c.request(0x3c, 0x00, 0x01, b'', timeout=0.35)\n"
        "        p = r.payload\n"
        "        if len(p) >= 22:\n"
        "            out['model'] = p[2:18].split(b'\\x00', 1)[0].decode('ascii', 'replace').strip()\n"
        "            out['build'] = '.'.join(f'{b:02d}' for b in p[18:22][::-1])\n"
        "    except Exception:\n"
        "        pass\n"
        "    try:\n"
        "        rb = c.request(0x59, 0x0d, 0x1a, b'\\x00', timeout=0.35)\n"
        "        pb = rb.payload\n"
        "        if len(pb) >= 3:\n"
        "            out['bat_pct'] = pb[0]\n"
        "            out['bat_v'] = round((pb[1] | (pb[2] << 8)) / 1000.0, 2)\n"
        "    except Exception:\n"
        "        pass\n"
        "    t.close()\n"
        "except Exception as exc:\n"
        "    out['error'] = str(exc)\n"
        "print(json.dumps(out))\n"
    )
    try:
        r = subprocess.run(
            [PY32_EXE, "-c", probe_py],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3.0, check=False,
            env=clean_sub_env(True), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and r.stdout.strip():
            import json
            data = json.loads(r.stdout.strip().splitlines()[-1])
            info.update(data)
    except Exception as exc:
        info["error"] = str(exc)

    if info["usb"]:
        try:
            pr = subprocess.run(
                ["ping", "-n", "1", "-w", "350", host],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=1.5, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            info["rndis"] = (pr.returncode == 0)
        except Exception:
            pass

        # Quick optional check for external fw if build matched or adb happens to be online
        if EXPECTED_MODEL in info["model"].lower() and info["build"] == EXPECTED_BUILD:
            info["ext_fw"] = EXPECTED_EXT_FW
            info["fw_ok"] = True
        elif os.path.exists(ADB_EXE):
            try:
                ar = subprocess.run(
                    [ADB_EXE, "shell", "getprop dji.prop.external_version"],
                    capture_output=True, text=True, timeout=0.9, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                ext = ar.stdout.strip()
                if ext:
                    info["ext_fw"] = ext
                    info["fw_ok"] = (ext == EXPECTED_EXT_FW and EXPECTED_MODEL in info["model"].lower())
            except Exception:
                pass
    return info


def build_stream_args(aspect: str, no_battery: bool) -> list[str]:
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--stream-worker", "--aspect", aspect]
    else:
        cmd = [PYTHON_EXE, "-u", STREAM_SCRIPT, "--aspect", aspect]
    if no_battery:
        cmd.append("--no-battery")
    return cmd


class N3GuiApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("DJI Goggles N3 — PC Streamer")
        self.root.configure(bg="#14171D")
        self.root.resizable(False, False)
        icon_base = Path(getattr(sys, "_MEIPASS", BASE_DIR))
        icon_file = icon_base / "n3_icon.ico"
        if not icon_file.exists():
            icon_file = BASE_DIR / "n3_icon.ico"
        if icon_file.exists():
            try:
                self.root.iconbitmap(str(icon_file))
            except Exception:
                pass

        self.proc: subprocess.Popen[str] | None = None
        self.stopping = False
        self.closing = False
        self.ui_q: queue.Queue[tuple[str, object]] = queue.Queue()
        self._stop_probe = threading.Event()
        self._probe_lock = threading.Lock()
        self._goggles_ready = False

        self.aspect_var = tk.StringVar(value="1080p")
        self.no_battery_var = tk.BooleanVar(value=False)

        self.var_conn = tk.StringVar(value="Checking USB / RNDIS...")
        self.var_fw = tk.StringVar(value="Checking firmware...")
        self.var_bat = tk.StringVar(value="--")
        self.var_stream = tk.StringVar(value="Idle (Stock Goggles UI)")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._probe_loop, daemon=True).start()
        self.root.after(100, self._drain_queue)

    def _build_ui(self) -> None:
        pad = {"padx": 14, "pady": 8}
        bg = "#14171D"
        card_bg = "#1C212A"
        fg = "#F1F5F9"
        muted = "#94A3B8"

        hdr = tk.Frame(self.root, bg=bg)
        hdr.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(hdr, text="DJI Goggles N3 Streamer", bg=bg, fg=fg,
                 font=("Segoe UI", 14, "bold")).pack(side="left")

        # Status Card
        st_frame = tk.Frame(self.root, bg=card_bg, highlightbackground="#2A3241", highlightthickness=1)
        st_frame.pack(fill="x", **pad)
        st_frame.columnconfigure(1, weight=1)

        def add_row(row: int, label: str, var: tk.StringVar, init_col: str = fg) -> tk.Label:
            tk.Label(st_frame, text=label, bg=card_bg, fg=muted,
                     font=("Segoe UI", 9, "bold"), anchor="w").grid(row=row, column=0, sticky="w", padx=12, pady=5)
            val = tk.Label(st_frame, textvariable=var, bg=card_bg, fg=init_col,
                           font=("Segoe UI", 10), anchor="w", width=44)
            val.grid(row=row, column=1, sticky="w", padx=(4, 12), pady=5)
            return val

        self.lbl_conn = add_row(0, "Goggles:", self.var_conn)
        self.lbl_fw = add_row(1, "Firmware:", self.var_fw)
        self.lbl_bat = add_row(2, "Telemetry:", self.var_bat)
        self.lbl_stream = add_row(3, "Status:", self.var_stream)

        # Options Card
        opt_frame = tk.Frame(self.root, bg=card_bg, highlightbackground="#2A3241", highlightthickness=1)
        opt_frame.pack(fill="x", **pad)

        top_opt = tk.Frame(opt_frame, bg=card_bg)
        top_opt.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(top_opt, text="Aspect:", bg=card_bg, fg=muted, font=("Segoe UI", 9, "bold")).pack(side="left")
        style = ttk.Style()
        style.theme_use("clam")
        self.cmb_aspect = ttk.Combobox(top_opt, textvariable=self.aspect_var, values=("1080p", "16:9", "fit"),
                                       state="readonly", width=10)
        self.cmb_aspect.pack(side="left", padx=(8, 12))
        tk.Label(top_opt, text="1080p = zero-copy D3D11 -> NVENC", bg=card_bg, fg=muted,
                 font=("Segoe UI", 9)).pack(side="left")

        self.chk_bat = tk.Checkbutton(
            opt_frame, text="Hide HUD pill (--no-battery)",
            variable=self.no_battery_var, bg=card_bg, fg=fg,
            selectcolor="#0F172A", activebackground=card_bg, activeforeground=fg,
            font=("Segoe UI", 10), anchor="w",
        )
        self.chk_bat.pack(fill="x", padx=10, pady=(2, 8))

        # Action Buttons
        btn_frame = tk.Frame(self.root, bg=bg)
        btn_frame.pack(fill="x", padx=14, pady=(4, 6))
        self.btn_start = tk.Button(
            btn_frame, text="Start Streaming", command=self.start_streaming,
            bg="#22C55E", fg="#052E16", disabledforeground="#64748B",
            font=("Segoe UI", 10, "bold"), relief="flat", height=2, width=22, cursor="hand2",
        )
        self.btn_start.pack(side="left", expand=True, fill="x", padx=(0, 6))

        self.btn_stop = tk.Button(
            btn_frame, text="Stop Streaming", command=self.stop_streaming,
            bg="#EF4444", fg="#FFFFFF", disabledforeground="#64748B",
            font=("Segoe UI", 10, "bold"), relief="flat", height=2, width=22, state="disabled", cursor="hand2",
        )
        self.btn_stop.pack(side="left", expand=True, fill="x", padx=(6, 0))

        # Log Output
        log_frame = tk.Frame(self.root, bg=card_bg, highlightbackground="#2A3241", highlightthickness=1)
        log_frame.pack(fill="both", expand=True, padx=14, pady=(4, 14))
        self.txt_log = tk.Text(
            log_frame, height=8, width=62, bg="#0F1217", fg="#CBD5E1",
            font=("Consolas", 9), relief="flat", state="disabled", wrap="word",
        )
        self.txt_log.pack(fill="both", expand=True, padx=6, pady=6)

    def _append_log(self, line: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", line + "\n")
        if int(self.txt_log.index("end-1c").split(".")[0]) > 120:
            self.txt_log.delete("1.0", "20.0")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _probe_loop(self) -> None:
        while not self._stop_probe.is_set():
            if self.proc is None:
                with self._probe_lock:
                    if self.proc is not None:
                        continue
                    info = probe_goggles()
                self.ui_q.put(("probe", info))
            self._stop_probe.wait(2.5)

    def _apply_probe(self, info: dict) -> None:
        if self.proc is not None:
            return
        if info["usb"] and info["rndis"]:
            self.var_conn.set(f"Detected (USB + {GOGGLES_HOST})")
            self.lbl_conn.configure(fg="#4ADE80")
            self._goggles_ready = True
        elif info["usb"]:
            self.var_conn.set(f"USB OK, waiting for {GOGGLES_HOST}...")
            self.lbl_conn.configure(fg="#FBBF24")
            self._goggles_ready = False
        else:
            self.var_conn.set("Not detected (connect USB, OTG Wired Connection OFF)")
            self.lbl_conn.configure(fg="#F87171")
            self._goggles_ready = False

        if not info["usb"]:
            self.var_fw.set("--")
            self.lbl_fw.configure(fg="#94A3B8")
            self.var_bat.set("--")
        else:
            model = info["model"] or "unknown"
            build = info["build"] or "?"
            if info["fw_ok"]:
                self.var_fw.set(f"FW {info['ext_fw']} ({model} {build}) [OK]")
                self.lbl_fw.configure(fg="#4ADE80")
            elif info["model"] or info["ext_fw"]:
                ext = f"FW {info['ext_fw']} " if info["ext_fw"] else ""
                self.var_fw.set(f"{ext}({model} {build}) [Expected {EXPECTED_MODEL} {EXPECTED_EXT_FW}]")
                self.lbl_fw.configure(fg="#FBBF24")
            else:
                self.var_fw.set("Unable to read firmware via DUML")
                self.lbl_fw.configure(fg="#FBBF24")

            if info["bat_pct"] is not None:
                self.var_bat.set(f"Battery {info['bat_pct']}% ({info['bat_v']:.2f}V)")
            else:
                self.var_bat.set("--")

        self.btn_start.configure(state=("normal" if self._goggles_ready else "disabled"))

    def start_streaming(self) -> None:
        if self.proc is not None:
            return
        cmd = build_stream_args(
            self.aspect_var.get(),
            self.no_battery_var.get(),
        )
        self.stopping = False
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.cmb_aspect.configure(state="disabled")
        self.chk_bat.configure(state="disabled")
        self.var_stream.set("Starting goggles receiver...")
        self.lbl_stream.configure(fg="#FBBF24")
        self._append_log("> " + " ".join(cmd))

        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = clean_sub_env(True)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        with self._probe_lock:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=flags,
            )
        threading.Thread(target=self._read_stream, args=(self.proc,), daemon=True).start()

    def _read_stream(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            self.ui_q.put(("line", raw.rstrip("\r\n")))
        rc = proc.wait()
        self.ui_q.put(("exit", rc))

    def stop_streaming(self) -> None:
        if self.proc is None or self.stopping:
            return
        self.stopping = True
        self.btn_stop.configure(state="disabled")
        self.var_stream.set("Stopping & restoring stock goggles UI...")
        self.lbl_stream.configure(fg="#FBBF24")
        if self.proc.stdin is not None:
            try:
                self.proc.stdin.write("STOP\n")
                self.proc.stdin.flush()
            except Exception:
                pass
        try:
            self.proc.send_signal(signal.CTRL_BREAK_EVENT)
        except Exception:
            pass
        self.root.after(5000, self._force_stop_if_hung)

    def _force_stop_if_hung(self) -> None:
        if self.proc is not None and self.stopping:
            try:
                self.proc.kill()
            except Exception:
                pass

    def _drain_queue(self) -> None:
        while True:
            try:
                kind, payload = self.ui_q.get_nowait()
            except queue.Empty:
                break
            if kind == "probe":
                self._apply_probe(payload)  # type: ignore[arg-type]
            elif kind == "line":
                line = str(payload)
                m = _STAT_RE.search(line)
                if m:
                    fps, mbps, drop = m.group(1), m.group(2), m.group(3)
                    self.var_stream.set(f"Streaming {fps} fps | {mbps} Mbps | dropped={drop}")
                    self.lbl_stream.configure(fg="#4ADE80")
                    parts = []
                    if m.group(4):
                        parts.append(f"Battery {m.group(4)}% ({m.group(5)}V)")
                    if m.group(6):
                        parts.append(f"CPU {m.group(6)}\u00b0C")
                    if parts:
                        self.var_bat.set("  |  ".join(parts))
                else:
                    self._append_log(line)
                    if line.startswith("Streaming "):
                        self.var_stream.set("Streaming...")
                        self.lbl_stream.configure(fg="#4ADE80")
            elif kind == "exit":
                self.proc = None
                self.stopping = False
                self.btn_stop.configure(state="disabled")
                self.cmb_aspect.configure(state="readonly")
                self.chk_bat.configure(state="normal")
                self.var_stream.set("Idle (Stock Goggles UI)")
                self.lbl_stream.configure(fg="#F1F5F9")
                self._append_log(f"[stream exited code={payload}]")
                if self.closing:
                    self._stop_probe.set()
                    self.root.destroy()
                    return
                threading.Thread(
                    target=lambda: self.ui_q.put(("probe", probe_goggles())), daemon=True
                ).start()
        self.root.after(100, self._drain_queue)

    def _on_close(self) -> None:
        if self.proc is not None:
            self.closing = True
            self.stop_streaming()
            return
        self._stop_probe.set()
        self.root.destroy()


def self_test() -> int:
    assert build_stream_args("1080p", False)[-2:] == ["--aspect", "1080p"]
    assert build_stream_args("16:9", True)[-3:] == ["--aspect", "16:9", "--no-battery"]
    info = probe_goggles()
    root = tk.Tk()
    root.withdraw()
    app = N3GuiApp(root)
    app._apply_probe(info)
    app._stop_probe.set()
    root.destroy()
    print(f"n3_gui self-test: OK (usb={info['usb']} rndis={info['rndis']} model={info['model']} fw_ok={info['fw_ok']} bat={info['bat_pct']}%)")
    return 0


def main() -> int:
    if "--stream-worker" in sys.argv:
        import n3_stream
        idx = sys.argv.index("--stream-worker")
        return n3_stream.main(sys.argv[idx + 1:])
    if "--self-test" in sys.argv:
        return self_test()
    root = tk.Tk()
    N3GuiApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

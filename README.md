# DJI Goggles N3 — Low-Latency Windows PC Streamer

Stream your Windows desktop or FPV simulator directly to **DJI Goggles N3 (`zv300`)** over the USB-A to C cable at **1080p / 60 fps** with zero-copy GPU capture (`ddagrab` + `h264_nvenc`), a bottom-right **Battery % + SoC Temperature HUD**, and a standalone Windows GUI (`N3Streamer.exe`).

> **Disclaimer & Safety Warning:**
> This project is unofficial, independent, and not affiliated with or endorsed by DJI. Tested exclusively on **DJI Goggles N3 (`zv300`) running firmware `01.00.09.00`** (`ro.dji.build.version = 10.00.59.41`). Modifying `/vendor` carries brick/bootloop risk — **always take a verified partition backup before modifying anything**, never touch `/system` or `rpmb`, and always verify `/vendor` is mounted `ro` after pushing files. Use entirely at your own risk on hardware you own.

---

## Features

- **Zero-Copy 1080p60 Capture (`--aspect 1080p`):** Uses FFmpeg `ddagrab` (D3D11 Desktop Duplication) directly into `h264_nvenc` (`-preset p1 -tune ull -zerolatency 1`) with immediate `read1(65536)` + `-stats_enc_post SGLAU` AU framing over USB RNDIS (`192.168.60.2:5572`) — no intermediate CPU pixel copies or frame-boundary stalls.
- **Live Bottom-Right Battery & CPU Temp HUD ([n3_hud.py](n3_hud.py)):** Translucent, click-through Win32 GDI+ layered pill (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST`) positioned inside the captured region, updated live from goggles M7 fuel gauge (`DUML 0x59 cmd 0x0d/0x1a` over USB `MI_04`) and SoC thermal sensors (`temp0..4` served over TCP `5573` by `pc_display.so`). Can be toggled off with `--no-battery`.
- **Clean Receiver & Overlay Isolation:** On-device receiver clears `GRAP0` (`1920x1080` ARGB hardware plane), waits for an active display hook (`odji_display_hook_repush() == 0`), exits duplicate `dji_glasses` UI processes so stock screensavers/tutorials never pop up over the stream, and restores stock `dji.glasses_service 1` automatically when streaming stops.
- **Standalone Windows GUI ([n3_gui.py](n3_gui.py) / `N3Streamer.exe`):** Auto-detects USB (`2ca3:0020`), RNDIS (`192.168.60.2`), model/firmware compatibility (`zv300` / `01.00.09.00`), live battery/temperature telemetry, aspect mode (`1080p`, `16:9`, `fit`), `--no-battery` toggle, and clean **Start Streaming** / **Stop Streaming** controls without requiring ADB after initial setup.

---

## Repository Contents

| File | Description |
|---|---|
| `n3_gui.py` | Tkinter launcher GUI (with `--self-test` and `--stream-worker` dispatch for frozen builds) |
| `n3_stream.py` | Low-latency Windows capture, AU packetizer, DUML battery poller, and goggles RCE launcher |
| `n3_hud.py` | Transparent click-through Win32 GDI+ battery % + SoC °C overlay pill |
| `n3_icon.ico` | Multi-size application icon for the GUI window and `N3Streamer.exe` |
| `patches/opendji.patch` | Unified patch for `LAP87/OpenDJI` (`pc_display.c`, `pc_omx.c`, `test_pc_display.c`, `transport.py`) |
| `.gitignore` | Excludes local partition backups (`n3-backup/`), `tools/`, build temps, and upstream checkouts |

---

## Step-by-Step Setup Guide

### Prerequisites (Windows PC)
1. **DJI Goggles N3 (`zv300`)** on **firmware `01.00.09.00`** (`Settings > About > OTG Wired Connection` cannot be enabled when connected to PC. Boot Goggles first, then connect the cable).
2. **Windows 10/11 64-bit** with **NVIDIA GPU** (for `h264_nvenc` zero-copy; `--encoder libx264` is also available as CPU fallback).
3. **FFmpeg 9.1+** with `ddagrab` + `h264_nvenc` (e.g. `winget install Gyan.FFmpeg`).
4. **Python 3.11 (64-bit)** for `n3_gui.py` / `n3_stream.py`, plus **Python 3.11 (32-bit)** + `pyusb` + `libusb-win32` filter/driver (`tools/py32/py/python.exe`) if using 32-bit `libusb0.dll` on Windows.
5. **Android Platform Tools (`adb.exe`)** in `tools/platform-tools/` for initial backup and deploying `.so` mods.
6. **WSL2 / Linux + Android NDK r27c** (`aarch64-linux-android28-clang`) to compile the on-device shared libraries.

### Step 1 — Native Windows USB Drivers (Do Not Use `usbipd`)
Keep the goggles owned natively by Windows (do **not** bind/attach the whole composite device into WSL, which drops RNDIS and breaks low-latency streaming):
- **MI_00**: Keep the native Windows **Remote NDIS** driver (`192.168.60.1/24` host, `192.168.60.2` goggles).
- **MI_04**: Install **libusb-win32** (via Zadig or `libusb-win32`) for DUML / RCE (`0x5D 19/31`) and battery telemetry (`0x59 0x0d/0x1a`).
- **MI_08**: Standard **ADB Interface** driver (used when ADB is enabled for backup/mod push).

### Step 2 — Clone Upstream OpenDJI & Apply Patches
1. Clone [LAP87/OpenDJI](https://github.com/LAP87/OpenDJI) into `OpenDJI/` and apply our patch:
   ```powershell
   git -C OpenDJI apply ..\patches\opendji.patch
   ```
2. Enable root ADB on the N3 via blackbox RCE (`OpenDJI/tools/duml/exp_blackbox_rce.py`):
   ```sh
   foo;setprop service.adb.root 1;setprop sys.usb.config none;sleep 1;setprop sys.usb.config rndis,mass_storage,bulk,acm,adb
   ```
3. **Take a full partition backup first!** Back up all 21 partitions (`gpt`, `boot0/1`, `env`, `factory*`, `cali*`, `meta_raw`, `panic`, `scp*`, `tos*`, `normal*`, `vendor*`, `system*`) with SHA-256 verification before writing anything to `/vendor`. Keep backups strictly local (excluded by `.gitignore`).

### Step 3 — Build & Push On-Device Receiver Mods (`/vendor`)
1. In WSL with Android NDK r27c (`aarch64-linux-android28-clang`), build both modules from `OpenDJI/mods/`:
   - `mods/display-hook` -> `mod_display_hook.so`
   - `mods/pc-display` -> `mod_pc_display.so`
2. Run host unit tests in `OpenDJI/mods/mods/pc-display/`:
   - `test_pc_display` (`pc_display.c` AU parser & control framing)
   - `test_pc_omx` (OMX tunnel configuration & buffer lifecycle)
3. Push **both** flat `.so` files to `/vendor/` using `OpenDJI/tools/root/vendor_push.py` (which enforces atomic temp -> sync -> rename -> chmod 755 -> md5 verify -> `/vendor` remount `ro`):
   ```powershell
   tools\py32\py\python.exe OpenDJI\tools\root\vendor_push.py --push OpenDJI\mods\build\mod_display_hook.so /vendor/display_hook.so --yes --i-own-this-device
   tools\py32\py\python.exe OpenDJI\tools\root\vendor_push.py --push OpenDJI\mods\build\mod_pc_display.so /vendor/pc_display.so --yes --i-own-this-device
   ```
4. Verify `/vendor` is mounted **`ro`**:
   ```powershell
   tools\platform-tools\adb.exe shell "mount | grep ' /vendor '"
   ```

### Step 4 — Run the Streamer (GUI, EXE, or CLI)
Boot the goggles first, confirm **Settings > About > OTG Wired Connection** is **OFF**, plug the USB-A to USB-C cable into your PC, and wait ~3 seconds for `192.168.60.2` RNDIS to initialize, then launch:

- **Prebuilt EXE (after building Step 5):** Double-click `N3Streamer.exe`, confirm **Goggles** & **Firmware (`01.00.09.00`)** show green `[OK]`, choose aspect (`1080p` recommended), and click **Start Streaming**.
- **Python GUI:**
  ```powershell
  python n3_gui.py
  ```
- **CLI directly:**
  ```powershell
  python n3_stream.py --aspect 1080p
  ```
  Useful CLI flags:
  - `--aspect 1080p | 16:9 | fit` (`1080p` uses zero-copy center `1920x1080` D3D11 -> NVENC)
  - `--no-battery` (hide the bottom-right battery % + CPU °C HUD pill)
  - `--source test` (stream FFmpeg `testsrc2` pattern)
  - `--encoder nvenc | libx264`

### Step 5 — Build `N3Streamer.exe` Yourself (Optional)
```powershell
pip install pyinstaller pyusb
python -m PyInstaller --noconfirm --clean --onefile --windowed --name N3Streamer --icon n3_icon.ico --add-data "n3_icon.ico;." --paths . --hidden-import n3_stream --hidden-import n3_hud n3_gui.py
```
Keep `N3Streamer.exe` next to `tools/` and `OpenDJI/` (or attach `N3Streamer.exe` as a GitHub Release alongside the expected folder layout).

---

## Troubleshooting

- **Goggles not detected / `no goggles 2ca3:0020 on USB`:** Make sure **Settings > About > OTG Wired Connection** is switched OFF inside the goggles, and use a USB-A to C cable with data lines (not charge-only).
- **Goggles battery drains while plugged into PC:** In PC USB device mode (`pg_state: 0`, OTG OFF), a standard PC USB port does not fast-charge the 2S (`8.4V` max / `6.28V` cutoff) battery. Charge fully to `100%` (~`8.3–8.4V`) on a USB-C PD wall charger before long sessions so the fuel gauge stays calibrated.
- **HUD not visible in exclusive-fullscreen games:** Switch the simulator's display mode to **Borderless Windowed / Fullscreen Window** so Windows DWM composites the layered `WS_EX_TOPMOST` HUD pill into `ddagrab`.

---

## Credits & Upstream Attribution

This setup stands directly on the research and code of two open-source projects:

1. **[LAP87/OpenDJI](https://github.com/LAP87/OpenDJI)** (MIT)
   - N3 (`zv300`, fw `01.00.09.00`) `dji_blackbox` `19/31` RCE & `tools/duml` USB protocol library
   - Partition backup/restore methodology (`safe_restore.py`) and safe two-domain `/vendor` flat-file installer (`vendor_push.py`)
   - On-device display interposition (`mod_display_hook.so` / `duss_hal_display_push_frame` + `repush`)
   - Base MIT `mods/pc-display` receiver and `pc_omx.c` OMX `vc8000d -> OMX.dji.iv_renderer.yuv.extra_blending` tunnel implementation

2. **[AndriiShramko/shramko-goggles-link](https://github.com/AndriiShramko/shramko-goggles-link)** (AGPL-3.0)
   - Pioneered low-latency PC desktop/FPV-sim H.264 streaming over USB to DJI Goggles, the `[u32 LE len][Annex-B AU]` TCP `5572` framing convention (`n3h264live` / `eyepiece-pc`), release-fork UI handoff insight, and low-latency NVENC/FFmpeg streaming tuning inspiration

   
   Built with assistance from Google Antigravity (Gemini 4)
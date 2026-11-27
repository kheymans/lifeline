<div align="center">

# Lifeline

**Automatic primary / backup internet failover for Linux.**

A small desktop app that watches your main connection and, when it drops, moves your traffic to a backup link (for example a phone tether). When the main connection comes back, it switches back.

![Python](https://img.shields.io/badge/python-3-blue) ![Qt](https://img.shields.io/badge/PyQt6-GUI-green) ![Platform](https://img.shields.io/badge/platform-Linux%20%2B%20NetworkManager-lightgrey)

<img src="screenshot.jpg" alt="Lifeline main window" width="360">

</div>

## Overview

Lifeline is a single-file PyQt6 application. It pings a target of your choice through your primary network interface at a fixed interval. If a set number of consecutive checks fail, it changes route priorities so the backup interface carries your traffic. When the primary recovers, it can put things back automatically.

It does this at runtime only. Your NetworkManager connection profiles are never edited, and closing the app restores the original route metrics.

## Features

- **Automatic failover and switch-back** between a primary and a backup interface
- **Fast detection**: check interval from 1 to 120 seconds, with configurable failure count and ping timeout
- **Runtime only**: uses `nmcli device modify` for route metrics, nothing is written to your connection profiles
- **Restores on exit**: original metrics are put back when you stop the app or close the window
- **Alerts**: optional desktop notifications (`notify-send`) and short spoken announcements from bundled WAV files ("Connection lost", "Backup connected", "Connection restored")
- **Remembers your settings** in `lifeline_settings.json` next to the script
- **Safe with unplugged devices**: a saved interface that is not connected stays selected and is marked "not connected" instead of being wiped
- **Activity log** with a timestamped line for every check, failover and recovery

## How it works

| State | Primary metric | Backup metric |
|---|---|---|
| Normal (running) | 100 | 600 |
| Primary down (failed over) | 900 | 600 |

1. On start, Lifeline records the current route metric of both interfaces, then sets the primary to 100 and the backup to 600, so the primary is preferred.
2. Every N seconds it runs `ping -I <primary> -c 1 <target>`.
3. After the set number of consecutive failures, it raises the primary's metric to 900. The backup now has the lowest metric and takes over.
4. With auto switch-back on, it keeps checking the primary and sets it back to 100 when pings succeed again.
5. On stop or close, both interfaces get their original metrics back.

## Settings

| Setting | Default | Notes |
|---|---|---|
| Primary interface | none | e.g. `eth0`, `eno1` |
| Backup interface | none | e.g. a USB tether such as `enp14s0u1` |
| Ping target | `1.1.1.1` | Any reachable host or IP |
| Check every (s) | 5 | 1 to 120 |
| Failures before switch | 3 | 1 to 20 consecutive failed checks |
| Ping timeout (s) | 2 | 1 to 10, per ping |
| Switch back automatically | on | |
| Desktop notifications | on | Needs `notify-send` |
| Voice announcements | on | Needs `paplay`, `aplay` or `ffplay` |

All settings are saved on every change.

## Files

| File | Size | Purpose |
|---|---|---|
| `lifeline.py` | 20.5 KB (548 lines) | The application |
| `lifeline_icon_512.png` | 44.4 KB | App icon, loaded from next to the script |
| `lifeline.desktop` | 241 B | Launcher entry for the app menu and taskbar icon |
| `connection_lost.wav` | 76.8 KB | Voice alert |
| `backup_connected.wav` | 86.4 KB | Voice alert |
| `connection_restored.wav` | 94.1 KB | Voice alert |
| `screenshot.jpg` | 69.9 KB | Screenshot used in this README |
| `lifeline_settings.json` | created at first run | Your saved settings (not in the repo) |

Total download is about 0.4 MB. Keep the script, icon and WAV files in the same folder.

## Requirements

- Linux with NetworkManager (`nmcli`)
- Python 3
- PyQt6: `sudo pacman -S python-pyqt6` (Arch / CachyOS) or `pip install PyQt6`
- Optional: `notify-send` for notifications, and one of `paplay`, `aplay` or `ffplay` for sound

## Install and run

```bash
git clone https://github.com/kheymans/lifeline.git
cd lifeline
python lifeline.py
```

Pick your primary and backup interfaces, press **Start backup mode**, and leave it running. Press **Stop and restore normal mode** or close the window to restore your normal routing.

### App menu entry and taskbar icon (KDE / Wayland)

The taskbar matches the window to its icon through a desktop file.

1. Open `lifeline.desktop` and replace both `/home/USER/lifeline/` paths with the folder where you put the files.
2. Copy it: `cp lifeline.desktop ~/.local/share/applications/`
3. Launch Lifeline from the app menu. If the entry does not show up, run `kbuildsycoca6` first.

Without the desktop file the app works the same, only the taskbar icon mapping is missing.

## Notes

- Changing route metrics needs NetworkManager permission, which is normally granted to the active local user.
- Lifeline only changes route priority. It does not bring interfaces up or down and does not touch DNS.
- Voice alerts play from WAV files with the first available player. If a WAV or player is missing, the app falls back to a terminal bell.

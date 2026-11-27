# Lifeline

A small PyQt6 desktop app for Linux that fails your internet over from a primary connection to a backup (for example Ethernet to a phone tether) when the primary stops working, and switches back when it returns.

## How it works

- Pings a target (default a public DNS address) through the primary interface at a set interval.
- After a set number of failed checks, it raises the backup's priority using `nmcli device modify ... ipv4.route-metric`.
- Optionally switches back automatically when the primary recovers.
- Changes are runtime only. Your NetworkManager connection profiles are never edited, and closing the app restores the original route metrics.
- Desktop notifications (`notify-send`) and short spoken alerts ("Connection lost", "Backup connected", "Connection restored") played from bundled WAV files. No speech synthesis.
- All settings (interfaces, ping target, check interval, failures before switch, timeout, checkboxes) are saved to `lifeline_settings.json` next to the script and restored on launch. If a saved interface is unplugged, it stays selected and is marked "not connected".

## Requirements

- Linux with NetworkManager (`nmcli`)
- Python 3 and PyQt6 (`pacman -S python-pyqt6`, or `pip install PyQt6`)
- Optional: `paplay`, `aplay` or `ffplay` for sound; `notify-send` for notifications

## Run

Keep these in one folder:

```
lifeline.py
lifeline_icon_512.png
connection_lost.wav
backup_connected.wav
connection_restored.wav
```

```
python lifeline.py
```

## Taskbar icon (KDE / Wayland)

1. Edit `lifeline.desktop` and replace both `/home/USER/lifeline/` with the real folder path.
2. `cp lifeline.desktop ~/.local/share/applications/`
3. Relaunch from the app menu. If it does not show up, run `kbuildsycoca6` first.

Without the desktop file the app still runs, just without the taskbar icon mapping.

## Notes

The check interval can be as low as 1 second. Changing routes needs permission from NetworkManager, which normally allows it for the active local user.

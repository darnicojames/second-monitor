# Wireless Second Monitor

Turn one laptop into a second monitor for another laptop over the same WiFi.

## GUI app (recommended)

Run the app on both laptops. They auto-detect each other on the same WiFi.

```bash
python app.py
```

Or use the built executable: `dist/SecondMonitor.exe`.

In the app:
- Click "Share my screen (Sender)" on the primary laptop.
- Click "Use as monitor (Receiver)" on the display laptop.
- The app lists nearby devices running the same software.
- ESC closes the fullscreen display; F toggles fullscreen.

## Command line (advanced)

Sender (primary laptop):
```bash
python sender.py
```

Receiver (display laptop):
```bash
python receiver.py
```

## Setup

```bash
pip install -r requirements.txt

Default data port: 55100. Default discovery port: 55102.
Allow the app through Windows Firewall on TCP 55100 and UDP 55102.
```

To rebuild the .exe:
```bash
python -m PyInstaller --onefile --windowed --name SecondMonitor app.py
```

## Options

Sender: `--host`, `--port`, `--monitor`, `--fps`, `--quality`, `--scale`, `--token`
Receiver: `--port`, `--token`, `--no-fullscreen`

## Tips for 60 FPS

- Lower `--quality` (e.g. 60) and/or `--scale` (e.g. 0.75).
- Use a 5 GHz WiFi network.
- Close heavy apps on both laptops.

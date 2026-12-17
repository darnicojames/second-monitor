"""Sender: stream this laptop's screen to a second-monitor receiver.

Run on the primary laptop:
    python sender.py [--host 192.168.1.5] [--fps 60] [--quality 70] [--scale 1.0]
If --host is omitted, the sender auto-discovers a receiver on the same WiFi.
"""

import argparse
import socket
import threading
import time

import cv2
import mss
import numpy as np

from common import DISCOVERY_PORT, discover_receivers, send_frame, recv_handshake


def main():
    parser = argparse.ArgumentParser(description="Second-monitor sender")
    parser.add_argument("--host", default="", help="Receiver IP (auto-discover if empty)")
    parser.add_argument("--port", type=int, default=55100)
    parser.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT)
    parser.add_argument("--monitor", type=int, default=1, help="mss monitor index (0 = all)")
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--quality", type=int, default=70, help="JPEG quality 1-95")
    parser.add_argument("--scale", type=float, default=1.0, help="Capture scale (e.g. 0.75)")
    parser.add_argument("--token", default="", help="Shared secret (must match receiver)")
    args = parser.parse_args()

    quality = max(1, min(95, args.quality))
    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), quality]

    while True:
        host = args.host
        port = args.port
        if not host:
            print("[sender] discovering receivers on WiFi...")
            receivers = discover_receivers(timeout=5.0, discovery_port=args.discovery_port)
            if not receivers:
                print("[sender] no receiver found. Retrying in 3s...")
                time.sleep(3)
                continue
            if len(receivers) == 1:
                host, port, needs_token = receivers[0]
            else:
                print("[sender] multiple receivers found:")
                for i, (ip, p, tok) in enumerate(receivers):
                    print(f"  {i}: {ip}:{p}{' (token)' if tok else ''}")
                host, port, needs_token = receivers[0]
                print(f"[sender] using {host}:{port}")
            if needs_token and not args.token:
                print("[sender] receiver requires a token; pass --token")
        if not host:
            time.sleep(3)
            continue

        print(f"[sender] connecting to {host}:{port} ...")
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(10)
            sock.connect((host, port))
        except Exception as e:
            print(f"[sender] connect failed: {e}. Retrying in 3s...")
            time.sleep(3)
            continue

        # Handshake
        sock.settimeout(2)
        ok, res = recv_handshake(sock)
        if not ok:
            print("Handshake failed: port did not respond as Second Monitor")
            try:
                sock.close()
            except Exception:
                pass
            time.sleep(3)
            continue
        print(f"[sender] handshake OK: {res}")
        sock.settimeout(3)

        if args.token:
            try:
                sock.sendall(f"AUTH {args.token}\n".encode())
            except Exception as e:
                print(f"[sender] auth send failed: {e}")
                sock.close()
                time.sleep(3)
                continue

        print(f"[sender] connected. monitor={args.monitor} fps={args.fps} quality={quality} scale={args.scale}")

        sct = mss.MSS()
        monitors = sct.monitors
        if args.monitor < 0 or args.monitor >= len(monitors):
            print(f"[sender] invalid monitor {args.monitor}; available 0..{len(monitors)-1}")
            args.monitor = 1
        mon = monitors[args.monitor]
        print(f"[sender] capturing monitor {args.monitor}: {mon['width']}x{mon['height']}")

        target_interval = 1.0 / max(1, args.fps)
        frame_count = 0
        last_report = time.time()
        try:
            while True:
                loop_start = time.perf_counter()
                img = sct.grab(mon)
                frame = np.array(img)  # BGRA
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
                if args.scale != 1.0:
                    nw = max(1, int(frame.shape[1] * args.scale))
                    nh = max(1, int(frame.shape[0] * args.scale))
                    frame = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
                ok, enc = cv2.imencode(".jpg", frame, encode_params)
                if not ok:
                    continue
                data = enc.tobytes()
                try:
                    send_frame(sock, data)
                except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError) as e:
                    print(f"[sender] send failed: {e}")
                    break

                frame_count += 1
                now = time.time()
                if now - last_report >= 1.0:
                    fps = frame_count / (now - last_report)
                    print(f"[sender] fps={fps:.1f}  frame_bytes={len(data)}")
                    frame_count = 0
                    last_report = now

                elapsed = time.perf_counter() - loop_start
                sleep_for = target_interval - elapsed
                if sleep_for > 0:
                    time.sleep(sleep_for)
        except KeyboardInterrupt:
            print("[sender] stopping")
        finally:
            try:
                sct.close()
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass
        print("[sender] connection lost. Reconnecting in 3s...")
        time.sleep(3)


if __name__ == "__main__":
    main()
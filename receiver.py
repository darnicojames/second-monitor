"""Receiver: turn this laptop into a second monitor.

Run on the laptop that will act as the display:
    python receiver.py [--port 55100] [--fullscreen] [--token SECRET]
"""

import argparse
import ctypes
import socket
import threading
import time

import cv2
import numpy as np

from common import (
    DISCOVERY_PORT,
    broadcast_presence,
    recv_frame,
    send_handshake,
)

WIN = "Second Monitor (ESC to quit, F fullscreen)"


def get_screen_size():
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        try:
            import tkinter as tk

            r = tk.Tk()
            r.withdraw()
            return r.winfo_screenwidth(), r.winfo_screenheight()
        except Exception:
            return 1920, 1080


def main():
    parser = argparse.ArgumentParser(description="Second-monitor receiver")
    parser.add_argument("--port", type=int, default=55100)
    parser.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT)
    parser.add_argument("--token", default="", help="Shared secret (must match sender)")
    parser.add_argument("--no-fullscreen", action="store_true")
    args = parser.parse_args()

    needs_token = bool(args.token)
    stop_event = threading.Event()

    threading.Thread(
        target=broadcast_presence,
        args=(args.port, needs_token, args.discovery_port, stop_event),
        daemon=True,
    ).start()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("0.0.0.0", args.port))
    except OSError as e:
        print(f"[receiver] bind failed on {args.port}: {e}")
        return
    srv.listen(4)
    print(f"[receiver] listening on 0.0.0.0:{args.port}")
    print(f"[receiver] discovery on UDP {args.discovery_port}")

    screen_w, screen_h = get_screen_size()
    print(f"[receiver] screen {screen_w}x{screen_h}")

    state = {
        "frame": None,
        "fps": 0.0,
        "frames": 0,
        "t0": time.time(),
        "connected": False,
        "lock": threading.Lock(),
    }

    def recv_loop(conn, addr):
        first = True
        while True:
            try:
                data = recv_frame(conn)
            except (socket.timeout, TimeoutError, OSError):
                data = None
            if data is None:
                print(f"[receiver] client disconnected: {addr[0]}:{addr[1]}")
                with state["lock"]:
                    state["connected"] = False
                    state["frame"] = None
                try:
                    conn.close()
                except Exception:
                    pass
                return
            arr = np.frombuffer(data, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is None:
                print("[receiver] decode failed")
                continue
            if first:
                print(f"[receiver] first frame received from {addr[0]}")
                first = False
            with state["lock"]:
                state["frame"] = frame
                state["frames"] += 1
                now = time.time()
                if now - state["t0"] >= 1.0:
                    state["fps"] = state["frames"] / (now - state["t0"])
                    state["frames"] = 0
                    state["t0"] = now

    def acceptor():
        while not stop_event.is_set():
            try:
                conn, addr = srv.accept()
            except OSError:
                break
            print(f"[receiver] client connected from {addr[0]}:{addr[1]}")
            if needs_token:
                buf = b""
                try:
                    while b"\n" not in buf:
                        chunk = conn.recv(64)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    chunk = b""
                line = buf.split(b"\n", 1)[0].decode("utf-8", "ignore").strip() if buf else ""
                if line != f"AUTH {args.token}":
                    print("[receiver] auth failed, closing")
                    try:
                        conn.close()
                    except Exception:
                        pass
                    continue
                print("[receiver] auth ok")
            # send handshake
            try:
                send_handshake(conn, screen_w, screen_h)
            except Exception as e:
                print(f"[receiver] handshake send failed: {e}")
                try:
                    conn.close()
                except Exception:
                    pass
                continue
            with state["lock"]:
                state["frame"] = None
                state["frames"] = 0
                state["t0"] = time.time()
                state["connected"] = True
            conn.settimeout(3)
            threading.Thread(target=recv_loop, args=(conn, addr), daemon=True).start()

    threading.Thread(target=acceptor, daemon=True).start()

    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    if not args.no_fullscreen:
        cv2.setWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    try:
        while True:
            with state["lock"]:
                frame = state["frame"]
                fps = state["fps"]
                connected = state["connected"]
            if frame is not None:
                h, w = frame.shape[:2]
                scale = min(screen_w / w, screen_h / h)
                nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
                resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
                canvas = np.zeros((screen_h, screen_w, 3), dtype=np.uint8)
                x = (screen_w - nw) // 2
                y = (screen_h - nh) // 2
                canvas[y:y + nh, x:x + nw] = resized
                cv2.putText(
                    canvas, f"FPS {fps:.1f}{'  (connected)' if connected else ''}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2,
                )
                cv2.imshow(WIN, canvas)
            else:
                canvas = np.zeros((screen_h, screen_w, 3), dtype=np.uint8)
                msg = "Waiting for sender..." if not connected else "Waiting for frames..."
                cv2.putText(canvas, msg, (screen_w // 4, screen_h // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.2, (200, 200, 200), 2)
                cv2.imshow(WIN, canvas)
            key = cv2.waitKey(10) & 0xFF
            if key == 27:
                break
            if key == ord("f"):
                prop = cv2.getWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN)
                newv = cv2.WINDOW_NORMAL if prop == cv2.WINDOW_FULLSCREEN else cv2.WINDOW_FULLSCREEN
                cv2.setWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN, newv)
    finally:
        stop_event.set()
        try:
            srv.close()
        except Exception:
            pass
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
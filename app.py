"""Second Monitor - GUI app.

Run (or build to .exe):
    python app.py
"""

import argparse
import ctypes
import socket
import threading
import time
import uuid

import cv2
import mss
import numpy as np
import tkinter as tk
from tkinter import ttk, scrolledtext
from PIL import Image, ImageTk

from common import MAX_FRAME_BYTES, recv_exact, recv_frame, send_frame, send_handshake, recv_handshake

APP_DISCOVERY_PORT = 55102
DATA_PORT = 55100
INSTANCE_ID = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"

try:
    import win32api
    import win32gui
except Exception:
    win32api = None
    win32gui = None


def get_screen_size():
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "unknown"


def broadcast_addresses():
    addrs = ["255.255.255.255"]
    ip = local_ip()
    if ip and ip != "unknown":
        parts = ip.split(".")
        if len(parts) == 4:
            subnet = ".".join(parts[:3]) + ".255"
            if subnet not in addrs:
                addrs.append(subnet)
    return addrs


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Second Monitor")
        self.root.geometry("620x640")

        self.mode = "idle"  # idle / sender / receiver
        self.running = False
        self.stop_event = threading.Event()
        self.peers = {}  # ip -> {mode, port, name, last}
        self.peers_lock = threading.Lock()
        self.data_sock = None
        self.conn = None
        self.log_lines = []
        self.manual_target = None
        self.manual_lock = threading.Lock()

        self.display_win = None
        self.display_label = None
        self._display_after_id = None
        self._recv_state = None

        self.vdd_attached = False
        self.sender_monitor_idx = 1
        self.monitor_index_by_label = {}
        self.monitor_var = tk.StringVar()

        self._build_ui()

        self.broadcast_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self.listen_thread = threading.Thread(target=self._listen_loop, daemon=True)
        self.broadcast_thread.start()
        self.listen_thread.start()

        self._refresh_peers()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log_msg(f"Local IP: {local_ip()}. Discovery port {APP_DISCOVERY_PORT}, data port {DATA_PORT}.")
        self.log_msg("Tip: on the other laptop press 'Use as monitor (Receiver)' first.")
        self.log_msg("If no peers appear, allow this app through Windows Firewall (UDP 55102, TCP 55100).")

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Second Monitor", font=("Segoe UI", 14, "bold")).pack(anchor=tk.W)
        ttk.Label(top, text="Both laptops must be on the same WiFi.", font=("Segoe UI", 9)).pack(anchor=tk.W)
        ttk.Label(top, text=f"This laptop IP: {local_ip()}", font=("Segoe UI", 9)).pack(anchor=tk.W)

        btns = ttk.Frame(self.root, padding=10)
        btns.pack(fill=tk.X)
        self.btn_sender = ttk.Button(btns, text="Share my screen (Sender)", command=self.start_sender)
        self.btn_sender.pack(side=tk.LEFT, padx=4)
        self.btn_receiver = ttk.Button(btns, text="Use as monitor (Receiver)", command=self.start_receiver)
        self.btn_receiver.pack(side=tk.LEFT, padx=4)
        self.btn_stop = ttk.Button(btns, text="Stop", command=self.stop, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=4)

        manual = ttk.Frame(self.root, padding=(10, 0))
        manual.pack(fill=tk.X)
        ttk.Label(manual, text="Manual receiver IP (if discovery fails):").pack(anchor=tk.W)
        row = ttk.Frame(manual)
        row.pack(fill=tk.X)
        self.manual_entry = ttk.Entry(row)
        self.manual_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(row, text="Connect as sender", command=self.start_sender_manual).pack(side=tk.LEFT)

        disp = ttk.Frame(self.root, padding=(10, 4))
        disp.pack(fill=tk.X)
        ttk.Label(disp, text="Display to share:").pack(anchor=tk.W)
        self.monitor_combo = ttk.Combobox(disp, textvariable=self.monitor_var, state="readonly")
        self.monitor_combo.pack(fill=tk.X)
        self.monitor_combo.bind("<<ComboboxSelected>>", self._on_monitor_select)

        vdd_row = ttk.Frame(self.root, padding=(10, 0))
        vdd_row.pack(fill=tk.X)
        ttk.Button(vdd_row, text="Install / Setup Virtual Display", command=self._install_vdd).pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="Idle. Choose a mode.")
        ttk.Label(self.root, textvariable=self.status_var, padding=10, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W)

        ttk.Label(self.root, text="Nearby devices on same WiFi:", padding=(10, 0)).pack(anchor=tk.W)
        self.peer_list = tk.Listbox(self.root, height=4)
        self.peer_list.pack(fill=tk.X, padx=10, pady=4)

        ttk.Label(self.root, text="Log:", padding=(10, 0)).pack(anchor=tk.W)
        self.log = scrolledtext.ScrolledText(self.root, height=12, state=tk.DISABLED, font=("Consolas", 9))
        self.log.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)

    def log_msg(self, msg):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self.log_lines.append(line)
        try:
            print(line, flush=True)
        except Exception:
            pass
        self.root.after(0, self._append_log, line)

    def _append_log(self, line):
        self.log.config(state=tk.NORMAL)
        self.log.insert(tk.END, line + "\n")
        self.log.see(tk.END)
        self.log.config(state=tk.DISABLED)

    def set_status(self, msg):
        self.root.after(0, lambda: self.status_var.set(msg))

    # ---------- discovery ----------
    def _broadcast_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        addrs = broadcast_addresses()
        self.log_msg(f"Broadcasting to: {', '.join(addrs)}")
        while not self.stop_event.is_set():
            msg = f"APP:{INSTANCE_ID}:{self.mode}:{DATA_PORT}".encode()
            for a in addrs:
                try:
                    sock.sendto(msg, (a, APP_DISCOVERY_PORT))
                except OSError:
                    pass
            time.sleep(2.0)
        sock.close()

    def _listen_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", APP_DISCOVERY_PORT))
            self.log_msg(f"Listening for peers on UDP {APP_DISCOVERY_PORT}.")
        except OSError as e:
            self.log_msg(f"Bind failed on {APP_DISCOVERY_PORT}: {e}")
            try:
                sock.bind(("", 0))
            except OSError:
                return
        sock.settimeout(1.0)
        while not self.stop_event.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                now = time.time()
                with self.peers_lock:
                    stale = [ip for ip, p in self.peers.items() if now - p["last"] > 8]
                    for ip in stale:
                        self.log_msg(f"Peer left: {ip}")
                        del self.peers[ip]
                continue
            text = data.decode("utf-8", "ignore").strip()
            if not text.startswith("APP:"):
                continue
            parts = text.split(":")
            if len(parts) < 4:
                continue
            _, inst, mode, port = parts[0], parts[1], parts[2], parts[3]
            if inst == INSTANCE_ID:
                continue
            try:
                port = int(port)
            except ValueError:
                port = DATA_PORT
            ip = addr[0]
            with self.peers_lock:
                if ip not in self.peers:
                    self.log_msg(f"Peer found: {ip} ({mode})")
                self.peers[ip] = {"mode": mode, "port": port, "name": inst, "last": time.time()}
        sock.close()

    def _refresh_peers(self):
        with self.peers_lock:
            peers = list(self.peers.items())
        self.peer_list.delete(0, tk.END)
        for ip, p in peers:
            self.peer_list.insert(tk.END, f"{ip}  ({p['mode']})  port {p['port']}")
        self.root.after(1500, self._refresh_peers)

    # ---------- modes ----------
    def start_sender(self):
        if self.running:
            return
        with self.manual_lock:
            self.manual_target = None
        self.running = True
        self.mode = "sender"
        self.stop_event.clear()
        self.btn_sender.config(state=tk.DISABLED)
        self.btn_receiver.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.log_msg("Sender mode started. Looking for a receiver on WiFi...")
        self.set_status("Sender: searching for receiver...")
        threading.Thread(target=self._sender_loop, daemon=True).start()

    def start_sender_manual(self):
        host = self.manual_entry.get().strip()
        if not host:
            self.log_msg("Enter a receiver IP first.")
            return
        if self.running:
            self.log_msg("Stop current mode first.")
            return
        with self.manual_lock:
            self.manual_target = host
        self.running = True
        self.mode = "sender"
        self.stop_event.clear()
        self.btn_sender.config(state=tk.DISABLED)
        self.btn_receiver.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.log_msg(f"Sender mode started. Manual target {host}:{DATA_PORT}.")
        self.set_status(f"Sender: connecting to {host}...")
        threading.Thread(target=self._sender_loop, daemon=True).start()

    def start_receiver(self):
        if self.running:
            return
        self.running = True
        self.mode = "receiver"
        self.stop_event.clear()
        self.btn_sender.config(state=tk.DISABLED)
        self.btn_receiver.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.log_msg("Receiver mode started. Listening for a sender...")
        self.set_status("Receiver: waiting for sender...")
        threading.Thread(target=self._receiver_loop, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self.running = False
        # detach VDD if attached
        if self.vdd_attached:
            try:
                from vdd_manager import detach_virtual_display

                detach_virtual_display()
            except Exception as e:
                self.log_msg(f"VDD detach error: {e}")
            self.vdd_attached = False
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        try:
            if self.data_sock:
                self.data_sock.close()
        except Exception:
            pass
        self.conn = None
        self.data_sock = None
        with self.manual_lock:
            self.manual_target = None
        if self._display_after_id is not None:
            try:
                self.root.after_cancel(self._display_after_id)
            except Exception:
                pass
            self._display_after_id = None
        if self.display_win is not None:
            try:
                self.display_win.destroy()
            except Exception:
                pass
            self.display_win = None
            self.display_label = None
        self.btn_sender.config(state=tk.NORMAL)
        self.btn_receiver.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.set_status("Idle. Choose a mode.")
        self.log_msg("Stopped.")

    def _on_monitor_select(self, event=None):
        lbl = self.monitor_var.get()
        idx = self.monitor_index_by_label.get(lbl)
        if idx is not None:
            self.sender_monitor_idx = idx

    def _update_monitor_choices(self, monitors):
        choices = []
        mapping = {}
        for i, m in enumerate(monitors):
            if i == 0:
                continue
            label = f"Display {i} ({'Primary' if i == 1 else 'Extended'}) {m['width']}x{m['height']} at ({m['left']},{m['top']})"
            choices.append(label)
            mapping[label] = i

        def apply():
            self.monitor_combo["values"] = choices
            self.monitor_index_by_label = mapping
            if choices:
                for lbl, idx in mapping.items():
                    if idx == self.sender_monitor_idx:
                        self.monitor_var.set(lbl)
                        break
                else:
                    self.monitor_var.set(choices[0])

        self.root.after(0, apply)

    def _install_vdd(self):
        def worker():
            try:
                from vdd_manager import setup_driver

                ok, msg = setup_driver()
                self.log_msg(msg)
                if not ok:
                    self.log_msg("Setup instructions: place a VDD installer in drivers/vdd/ or install Parsec VDD, then restart.")
            except Exception as e:
                self.log_msg(f"VDD setup error: {e}")

        threading.Thread(target=worker, daemon=True).start()

    # ---------- sender loop ----------
    def _sender_loop(self):
        import vdd_manager

        quality = 70
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), quality]
        vdd_created = False

        while not self.stop_event.is_set():
            with self.manual_lock:
                manual = self.manual_target
            if manual:
                target = (manual, DATA_PORT)
            else:
                target = None
                local = local_ip()
                local_prefix = ".".join(local.split(".")[:3])
                candidates = []
                with self.peers_lock:
                    for ip, p in self.peers.items():
                        if p["mode"] == "receiver":
                            candidates.append((ip, p["port"]))
                same = [c for c in candidates if c[0].startswith(local_prefix + ".")]
                pool = same if same else candidates
                if pool:
                    target = pool[0]
            if target is None:
                self.set_status("Sender: no receiver found yet, waiting...")
                time.sleep(2)
                continue

            host, port = target
            self.log_msg(f"Connecting to {host}:{port} ...")
            self.set_status(f"Sender: connecting to {host}:{port}")
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(10)
                sock.connect((host, port))
            except Exception as e:
                self.log_msg(f"Connect failed: {e}")
                time.sleep(3)
                continue

            # Handshake
            sock.settimeout(2)
            ok, res = recv_handshake(sock)
            if not ok:
                self.log_msg("Handshake failed: port did not respond as Second Monitor")
                try:
                    sock.close()
                except Exception:
                    pass
                time.sleep(3)
                continue
            handshake_res = res or "1920x1080"
            self.log_msg(f"Handshake OK: {handshake_res}")
            sock.settimeout(3)

            self.conn = sock
            self.log_msg(f"Connected to {host}:{port}. Streaming...")
            self.set_status(f"Sender: streaming to {host}")

            # VDD attach if needed
            try:
                w, h = handshake_res.split("x")
                w, h = int(w), int(h)
            except Exception:
                w, h = 1920, 1080

            sct = mss.MSS()
            monitors = sct.monitors
            if len(monitors) <= 2:
                self.log_msg("No extended display found. Attaching virtual display...")
                try:
                    attached = vdd_manager.attach_virtual_display(w, h, 60, timeout=3.0)
                except Exception as e:
                    attached = False
                    self.log_msg(f"VDD attach error: {e}")
                if attached:
                    vdd_created = True
                    self.vdd_attached = True
                    self.log_msg("Virtual display attached.")
                else:
                    self.log_msg("Virtual display not attached. VDD driver may not be installed.")
                    self.log_msg("Use 'Install / Setup Virtual Display' button for setup instructions.")

            # Poll monitors up to 3s
            deadline = time.time() + 3.0
            while time.time() < deadline and len(sct.monitors) <= 2:
                time.sleep(0.25)
                try:
                    sct.close()
                except Exception:
                    pass
                sct = mss.MSS()
            monitors = sct.monitors
            self._update_monitor_choices(monitors)

            if len(monitors) > 2:
                self.sender_monitor_idx = len(monitors) - 1
            else:
                self.sender_monitor_idx = 1 if len(monitors) > 1 else 0
            # update dropdown selection
            for lbl, idx in self.monitor_index_by_label.items():
                if idx == self.sender_monitor_idx:
                    self.root.after(0, lambda l=lbl: self.monitor_var.set(l))
                    break

            target_interval = 1.0 / 60.0
            frame_count = 0
            last_report = time.time()
            fps = 0.0
            try:
                while not self.stop_event.is_set():
                    loop_start = time.perf_counter()
                    idx = self.sender_monitor_idx
                    if idx < 0 or idx >= len(sct.monitors):
                        idx = 1 if len(sct.monitors) > 1 else 0
                    mon = sct.monitors[idx]
                    img = sct.grab(mon)
                    frame = np.array(img)
                    frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

                    # cursor overlay
                    if win32api is not None and win32gui is not None:
                        try:
                            cx, cy = win32api.GetCursorPos()
                            info = win32gui.GetCursorInfo()
                            visible = bool(info[0] & 1)
                        except Exception:
                            cx, cy, visible = 0, 0, False
                    else:
                        cx, cy, visible = 0, 0, False

                    if visible and mon["left"] <= cx < mon["left"] + mon["width"] and mon["top"] <= cy < mon["top"] + mon["height"]:
                        lx = cx - mon["left"]
                        ly = cy - mon["top"]
                        pts = np.array(
                            [
                                [lx, ly],
                                [lx, ly + 16],
                                [lx + 4, ly + 12],
                                [lx + 8, ly + 20],
                                [lx + 11, ly + 17],
                                [lx + 7, ly + 9],
                                [lx + 13, ly + 9],
                            ],
                            dtype=np.int32,
                        )
                        cv2.fillPoly(frame, [pts], (255, 255, 255))
                        cv2.polylines(frame, [pts], True, (0, 0, 0), 1, cv2.LINE_AA)

                    ok, enc = cv2.imencode(".jpg", frame, encode_params)
                    if not ok:
                        continue
                    data = enc.tobytes()
                    try:
                        send_frame(sock, data)
                    except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError) as e:
                        self.log_msg(f"Send failed: {e}")
                        break

                    frame_count += 1
                    now = time.time()
                    if now - last_report >= 1.0:
                        fps = frame_count / (now - last_report) if (now - last_report) > 0 else 0.0
                        self.set_status(f"Sender: streaming to {host}  FPS {fps:.1f}")
                        frame_count = 0
                        last_report = now

                    elapsed = time.perf_counter() - loop_start
                    sleep_for = target_interval - elapsed
                    if sleep_for > 0:
                        time.sleep(sleep_for)
            except Exception as e:
                self.log_msg(f"Capture error: {e}")
            finally:
                try:
                    sock.close()
                except Exception:
                    pass
                try:
                    sct.close()
                except Exception:
                    pass
                self.conn = None

            self.set_status(f"Sender: disconnected from {host}")
            self.log_msg("Connection lost. Reconnecting...")
            time.sleep(2)

        if vdd_created:
            try:
                vdd_manager.detach_virtual_display()
            except Exception as e:
                self.log_msg(f"VDD detach error: {e}")
            self.vdd_attached = False
        self.log_msg("Sender stopped.")

    # ---------- receiver loop ----------
    def _receiver_loop(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("0.0.0.0", DATA_PORT))
        except OSError as e:
            self.log_msg(f"Bind failed on {DATA_PORT}: {e}")
            return
        srv.listen(4)
        self.data_sock = srv
        self.log_msg(f"Listening on 0.0.0.0:{DATA_PORT}")

        screen_w, screen_h = get_screen_size()
        state = {"frame": None, "fps": 0.0, "frames": 0, "t0": time.time(), "lock": threading.Lock(), "first_frame": False}
        self._recv_state = state

        try:
            self.display_win = tk.Toplevel(self.root)
            self.display_win.title("Second Monitor")
            self.display_win.configure(bg="black")
            self.display_win.attributes("-fullscreen", True)
            self.display_label = tk.Label(self.display_win, bg="black")
            self.display_label.pack(fill=tk.BOTH, expand=True)
            self.display_win.bind("<Escape>", lambda e: self.root.after(0, self.stop))
        except Exception as e:
            self.log_msg(f"Display window error: {e}")
            self.display_win = None
            self.display_label = None

        def recv_loop(conn, addr):
            first = True
            while not self.stop_event.is_set():
                try:
                    data = recv_frame(conn)
                except Exception as e:
                    self.log_msg(f"recv error: {e}")
                    data = None
                if data is None:
                    self.log_msg(f"Client disconnected: {addr[0]}:{addr[1]}")
                    with state["lock"]:
                        state["frame"] = None
                    try:
                        conn.close()
                    except Exception:
                        pass
                    return
                arr = np.frombuffer(data, dtype=np.uint8)
                frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if frame is None:
                    self.log_msg("decode failed")
                    continue
                if first:
                    self.log_msg(f"First frame received from {addr[0]}")
                    first = False
                with state["lock"]:
                    state["frame"] = frame
                    state["frames"] += 1
                    now = time.time()
                    if now - state["t0"] >= 1.0:
                        state["fps"] = state["frames"] / (now - state["t0"])
                        self.log_msg(f"Receiver FPS: {state['fps']:.1f} ({state['frames']} frames)")
                        state["frames"] = 0
                        state["t0"] = now

        def acceptor():
            while not self.stop_event.is_set():
                try:
                    conn, addr = srv.accept()
                except OSError as e:
                    self.log_msg(f"accept error: {e}")
                    break
                self.log_msg(f"Client connected from {addr[0]}:{addr[1]}")
                # send handshake
                try:
                    send_handshake(conn, screen_w, screen_h)
                except Exception as e:
                    self.log_msg(f"Handshake send failed: {e}")
                    try:
                        conn.close()
                    except Exception:
                        pass
                    continue
                with state["lock"]:
                    state["frame"] = None
                    state["frames"] = 0
                    state["t0"] = time.time()
                conn.settimeout(3)
                threading.Thread(target=recv_loop, args=(conn, addr), daemon=True).start()

        threading.Thread(target=acceptor, daemon=True).start()

        def update_display():
            if self.stop_event.is_set():
                return
            with state["lock"]:
                frame = state["frame"]
                fps = state["fps"]
            if self.display_label is not None:
                try:
                    if frame is not None:
                        h, w = frame.shape[:2]
                        scale = min(screen_w / w, screen_h / h)
                        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
                        resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
                        resized = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
                        img = Image.fromarray(resized)
                        canvas = Image.new("RGB", (screen_w, screen_h), (0, 0, 0))
                        x = (screen_w - nw) // 2
                        y = (screen_h - nh) // 2
                        canvas.paste(img, (x, y))
                        photo = ImageTk.PhotoImage(canvas)
                        self.display_label.config(image=photo, text="")
                        self.display_label.image = photo
                    else:
                        self.display_label.config(image="", text="Waiting for sender...", fg="gray")
                except Exception as e:
                    self.log_msg(f"display error: {e}")
            self._display_after_id = self.root.after(33, update_display)

        self.root.after(0, update_display)
        self.log_msg("Receiver display running.")

    def _on_close(self):
        self.stop()
        self.stop_event.set()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["sender", "receiver"], default="")
    parser.add_argument("--host", default="")
    args, _ = parser.parse_known_args()
    root = tk.Tk()
    app = App(root)
    if args.mode == "receiver":
        root.after(200, app.start_receiver)
    elif args.mode == "sender":
        if args.host:
            app.manual_entry.insert(0, args.host)
            root.after(200, app.start_sender_manual)
        else:
            root.after(200, app.start_sender)
    root.mainloop()


if __name__ == "__main__":
    main()
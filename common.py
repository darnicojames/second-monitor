"""Shared helpers for the wireless second-monitor project."""

import socket
import struct
import threading
import time

DISCOVERY_PORT = 55102
DISCOVERY_MAGIC = "SECOND_MONITOR"
MAX_FRAME_BYTES = 50 * 1024 * 1024
HANDSHAKE_MAGIC = "SECOND_MONITOR_READY"


def send_frame(sock, data: bytes) -> None:
    sock.sendall(struct.pack(">I", len(data)) + data)


def recv_exact(sock, n: int):
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except (socket.timeout, TimeoutError, OSError):
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def recv_frame(sock):
    header = recv_exact(sock, 4)
    if header is None:
        return None
    (size,) = struct.unpack(">I", header)
    if size == 0 or size > MAX_FRAME_BYTES:
        return None
    return recv_exact(sock, size)


def send_handshake(sock, width: int, height: int) -> None:
    sock.sendall(f"{HANDSHAKE_MAGIC}|{width}x{height}\n".encode())


def recv_handshake(sock, timeout: float = 2.0):
    """Return (ok, resolution_str). Sets socket timeout while reading."""
    sock.settimeout(timeout)
    buf = b""
    try:
        while b"\n" not in buf:
            chunk = sock.recv(256)
            if not chunk:
                return False, None
            buf += chunk
            if len(buf) > 1024:
                break
    except (socket.timeout, TimeoutError, OSError):
        return False, None
    line = buf.split(b"\n", 1)[0].decode("utf-8", "ignore").strip()
    if not line.startswith(HANDSHAKE_MAGIC + "|"):
        return False, None
    res = line.split("|", 1)[1].strip()
    return True, res


def discover_receivers(timeout: float = 5.0, discovery_port: int = DISCOVERY_PORT):
    """Listen for UDP broadcasts from receivers. Return list of (ip, tcp_port, needs_token)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("", discovery_port))
    except OSError:
        sock.bind(("", 0))
    sock.settimeout(0.5)
    found = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(1024)
        except socket.timeout:
            continue
        text = data.decode("utf-8", "ignore").strip()
        if not text.startswith(DISCOVERY_MAGIC + ":"):
            continue
        parts = text.split(":")
        if len(parts) < 2:
            continue
        try:
            tcp_port = int(parts[1])
        except ValueError:
            continue
        needs_token = parts[2] == "1" if len(parts) > 2 else False
        ip = addr[0]
        found[(ip, tcp_port)] = needs_token
    sock.close()
    return [(ip, port, tok) for (ip, port), tok in found.items()]


def _local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def broadcast_presence(tcp_port: int, needs_token: bool, discovery_port: int = DISCOVERY_PORT, stop_event=None):
    """Broadcast receiver presence on UDP until stop_event is set."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    msg = f"{DISCOVERY_MAGIC}:{tcp_port}:{'1' if needs_token else '0'}".encode()
    targets = ["255.255.255.255"]
    ip = _local_ip()
    if ip:
        parts = ip.split(".")
        if len(parts) == 4:
            subnet = ".".join(parts[:3]) + ".255"
            if subnet not in targets:
                targets.append(subnet)
    while stop_event is None or not stop_event.is_set():
        for t in targets:
            try:
                sock.sendto(msg, (t, discovery_port))
            except OSError:
                pass
        time.sleep(2.0)
    sock.close()
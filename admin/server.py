#!/usr/bin/env python3
"""
Drita SMP - Containerized Mobile-First Admin Panel (PWA)
Zero-dependency Python 3.12 stdlib server:
  - Controls Minecraft & stack containers via Docker Engine Unix Socket (/var/run/docker.sock)
  - Queries live player list via Minecraft Server List Ping (SLP) - zero RCON log spam
  - Executes Minecraft commands via native RCON protocol + console pipe (/mcdata/.console_in)
  - Manages Join-MOTD datapack, player playtime history, and streaming world backup downloads
  - Secured with HMAC-SHA256 HttpOnly session cookies, constant-time password check & IP rate limiting
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import struct
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8090"))
DOCKER_SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")

MC_CONTAINER = os.environ.get("MC_CONTAINER", "drita-smp")
BACKUP_CONTAINER = os.environ.get("BACKUP_CONTAINER", "drita-smp-backups")
ALLOWED_CONTAINERS = [
    MC_CONTAINER,
    BACKUP_CONTAINER,
    os.environ.get("WEB_CONTAINER", "drita-smp-web"),
    os.environ.get("ADMIN_CONTAINER", "drita-smp-admin"),
    os.environ.get("CADDY_CONTAINER", "drita-smp-caddy"),
]

MC_HOST = os.environ.get("MC_HOST", "mc")
MC_PORT = int(os.environ.get("MC_PORT", "25565"))
RCON_PORT = int(os.environ.get("RCON_PORT", "25575"))
RCON_PASSWORD = os.environ.get("RCON_PASSWORD", "")

MC_DATA_DIR = Path(os.environ.get("MC_DATA_DIR", "/mcdata"))
BACKUPS_DIR = Path(os.environ.get("BACKUPS_DIR", "/backups"))
MODPACKS_DIR = Path(os.environ.get("MODPACKS_DIR", "/modpacks"))
SITE_DOMAIN = os.environ.get("SITE_DOMAIN", "mc.drita.no")
SERVER_ADDRESS = os.environ.get("SERVER_ADDRESS", "mc.drita.no")

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "").strip()
SESSION_SECRET = (
    os.environ.get("ADMIN_SESSION_SECRET", "").strip().encode("utf-8")
    or hashlib.sha256((ADMIN_PASSWORD + ":drita-admin-v2").encode("utf-8")).digest()
    if ADMIN_PASSWORD
    else secrets.token_bytes(32)
)
SESSION_TTL = 60 * 60 * 24 * 7  # 7 days
COOKIE_NAME = "drita_admin_session"

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


# ---------------------------------------------------------------------------
# Security: Rate Limiter & Signed Sessions
# ---------------------------------------------------------------------------
_rate_lock = threading.Lock()
_failed_attempts: dict[str, list[float]] = {}
MAX_ATTEMPTS = 5
WINDOW_SEC = 900  # 15 minutes


def is_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    with _rate_lock:
        recent = [t for t in _failed_attempts.get(ip, []) if now - t < WINDOW_SEC]
        _failed_attempts[ip] = recent
        return len(recent) >= MAX_ATTEMPTS


def record_failed_attempt(ip: str) -> None:
    now = time.monotonic()
    with _rate_lock:
        recent = [t for t in _failed_attempts.get(ip, []) if now - t < WINDOW_SEC]
        recent.append(now)
        _failed_attempts[ip] = recent


def clear_failed_attempts(ip: str) -> None:
    with _rate_lock:
        _failed_attempts.pop(ip, None)


def create_session_token() -> str:
    exp = int(time.time()) + SESSION_TTL
    nonce = secrets.token_hex(12)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: str) -> bool:
    if not ADMIN_PASSWORD or not token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    try:
        if int(exp_s) < int(time.time()):
            return False
    except ValueError:
        return False
    payload = f"{exp_s}.{nonce}"
    expected = hmac.new(SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


# ---------------------------------------------------------------------------
# Docker Engine Unix Socket Client (pure stdlib)
# ---------------------------------------------------------------------------
class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 20.0):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def docker_api(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 20.0,
    raw_bytes: bool = False,
) -> tuple[int, dict | list | bytes | str]:
    conn = UnixHTTPConnection(DOCKER_SOCKET, timeout=timeout)
    headers = {}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        if raw_bytes:
            return resp.status, data
        text = data.decode("utf-8", errors="replace")
        if not text:
            return resp.status, {}
        try:
            return resp.status, json.loads(text)
        except json.JSONDecodeError:
            return resp.status, text
    finally:
        conn.close()


def demux_docker_logs(raw: bytes) -> str:
    """Handles both Docker multiplexed streams (8-byte frame headers) and TTY raw logs."""
    if not raw:
        return ""
    if len(raw) >= 8 and raw[0] in (1, 2) and raw[1:4] == b"\x00\x00\x00":
        out = bytearray()
        pos = 0
        n = len(raw)
        while pos + 8 <= n:
            stream_type = raw[pos]
            if stream_type not in (0, 1, 2) or raw[pos + 1 : pos + 4] != b"\x00\x00\x00":
                return strip_ansi(raw.decode("utf-8", errors="replace"))
            size = struct.unpack(">I", raw[pos + 4 : pos + 8])[0]
            pos += 8
            out.extend(raw[pos : pos + size])
            pos += size
        return strip_ansi(out.decode("utf-8", errors="replace"))
    return strip_ansi(raw.decode("utf-8", errors="replace"))


def get_container_logs(container: str, tail: int = 200) -> dict:
    if container not in ALLOWED_CONTAINERS:
        return {"ok": False, "stderr": "Ugyldig container"}
    try:
        status, raw = docker_api(
            "GET",
            f"/containers/{quote(container)}/logs?stdout=1&stderr=1&tail={tail}",
            timeout=12.0,
            raw_bytes=True,
        )
        if status != 200:
            return {"ok": False, "stderr": f"Docker HTTP {status}"}
        assert isinstance(raw, bytes)
        return {"ok": True, "stdout": demux_docker_logs(raw), "stderr": ""}
    except Exception as exc:
        return {"ok": False, "stdout": "", "stderr": str(exc)}


def get_container_stats(container: str) -> dict:
    try:
        status, data = docker_api("GET", f"/containers/{quote(container)}/stats?stream=false", timeout=8.0)
        if status != 200 or not isinstance(data, dict):
            return {"cpu": "-", "mem": "-", "mem_perc": "-"}
        cpu_delta = (
            data.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
            - data.get("precpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
        )
        sys_delta = (
            data.get("cpu_stats", {}).get("system_cpu_usage", 0)
            - data.get("precpu_stats", {}).get("system_cpu_usage", 0)
        )
        cpus = data.get("cpu_stats", {}).get("online_cpus") or 1
        cpu_pct = (cpu_delta / sys_delta) * cpus * 100.0 if sys_delta > 0 and cpu_delta > 0 else 0.0

        mem_stats = data.get("memory_stats", {})
        usage = mem_stats.get("usage", 0)
        cache = mem_stats.get("stats", {}).get("inactive_file", 0) or mem_stats.get("stats", {}).get("cache", 0)
        used = max(0, usage - cache)
        limit = mem_stats.get("limit", 1) or 1
        mem_pct = (used / limit) * 100.0

        def fmt_mem(b: int) -> str:
            if b >= 1024**3:
                return f"{b / (1024**3):.2f} GiB"
            return f"{b / (1024**2):.0f} MiB"

        return {
            "cpu": f"{cpu_pct:.1f}%",
            "mem": f"{fmt_mem(used)} / {fmt_mem(limit)}",
            "mem_perc": f"{mem_pct:.1f}%",
        }
    except Exception:
        return {"cpu": "-", "mem": "-", "mem_perc": "-"}


def docker_container_action(action: str) -> dict:
    try:
        if action in ("start", "stop", "restart"):
            timeout = 45.0 if action != "start" else 25.0
            status, body = docker_api("POST", f"/containers/{quote(MC_CONTAINER)}/{action}", timeout=timeout)
            if status in (200, 204, 304):
                return {"ok": True, "stdout": f"{MC_CONTAINER}: {action} utført!", "stderr": ""}
            return {"ok": False, "stdout": "", "stderr": f"Docker HTTP {status}: {body}"}

        if action == "backup":
            status, exec_info = docker_api(
                "POST",
                f"/containers/{quote(BACKUP_CONTAINER)}/exec",
                body={
                    "AttachStdout": True,
                    "AttachStderr": True,
                    "Cmd": ["backup", "now"],
                },
                timeout=15.0,
            )
            if status != 201 or not isinstance(exec_info, dict) or not exec_info.get("Id"):
                return {"ok": False, "stdout": "", "stderr": f"Klarte ikke å opprette backup-jobb ({status})"}
            exec_id = exec_info["Id"]
            # Start detached so large world backups don't time out the HTTP request
            s2, _ = docker_api(
                "POST",
                f"/exec/{quote(exec_id)}/start",
                body={"Detach": True, "Tty": False},
                timeout=15.0,
                raw_bytes=True,
            )
            if s2 in (200, 204):
                return {
                    "ok": True,
                    "stdout": "Backup startet i bakgrunnen! Følg fremdrift i loggen til drita-smp-backups.",
                    "stderr": "",
                }
            return {"ok": False, "stdout": "", "stderr": f"Backup start feilet (HTTP {s2})"}

        return {"ok": False, "stdout": "", "stderr": "Ukjent handling"}
    except Exception as exc:
        return {"ok": False, "stdout": "", "stderr": str(exc)}


# ---------------------------------------------------------------------------
# Minecraft SLP (Player Status) & RCON Client (pure stdlib)
# ---------------------------------------------------------------------------
def _pack_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            b |= 0x80
        out.append(b)
        if not val:
            break
    return bytes(out)


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("EOF")
        buf.extend(chunk)
    return bytes(buf)


def _read_varint(sock: socket.socket) -> int:
    num = 0
    res = 0
    while True:
        b = _read_exact(sock, 1)[0]
        res |= (b & 0x7F) << (7 * num)
        num += 1
        if num > 5:
            raise ValueError("VarInt too big")
        if (b & 0x80) == 0:
            break
    return res


def ping_minecraft() -> dict:
    try:
        with socket.create_connection((MC_HOST, MC_PORT), timeout=2.5) as sock:
            sock.settimeout(2.5)
            hb = MC_HOST.encode("utf-8")
            body = b"\x00" + _pack_varint(767) + _pack_varint(len(hb)) + hb + struct.pack(">H", MC_PORT) + _pack_varint(1)
            sock.sendall(_pack_varint(len(body)) + body)
            sock.sendall(b"\x01\x00")
            _read_varint(sock)
            if _read_varint(sock) != 0x00:
                raise ValueError("bad packet")
            jlen = _read_varint(sock)
            payload = json.loads(_read_exact(sock, jlen).decode("utf-8"))
            players = payload.get("players", {})
            sample = players.get("sample") or []
            return {
                "online": int(players.get("online", 0)),
                "max": int(players.get("max", 12)),
                "names": [p.get("name", "") for p in sample if p.get("name")],
                "up": True,
            }
    except Exception:
        return {"online": 0, "max": 12, "names": [], "up": False}


def _rcon_send(sock: socket.socket, req_id: int, pkt_type: int, text: str) -> tuple[int, int, str]:
    payload = struct.pack("<ii", req_id, pkt_type) + text.encode("utf-8") + b"\x00\x00"
    sock.sendall(struct.pack("<i", len(payload)) + payload)
    raw_len = _read_exact(sock, 4)
    plen = struct.unpack("<i", raw_len)[0]
    data = _read_exact(sock, plen)
    rid, rtype = struct.unpack("<ii", data[:8])
    rtext = data[8:-2].decode("utf-8", errors="replace")
    return rid, rtype, rtext


def run_rcon(mc_command: str) -> dict:
    cleaned = mc_command.strip().lstrip("/")
    if not cleaned:
        return {"ok": False, "stdout": "", "stderr": "Tom kommando"}
    if not RCON_PASSWORD:
        return {"ok": False, "stdout": "", "stderr": "RCON_PASSWORD mangler i container-miljøet"}

    first_word = cleaned.split()[0].lower()
    if first_word in ("spark", "bluemap"):
        # Async commands respond directly to server console; capture fresh lines from Docker logs
        before_logs = get_container_logs(MC_CONTAINER, tail=300).get("stdout", "").splitlines()
        pipe = MC_DATA_DIR / ".console_in"
        sent = False
        if pipe.exists():
            try:
                fd = os.open(str(pipe), os.O_WRONLY | os.O_NONBLOCK)
                try:
                    os.write(fd, (cleaned + "\n").encode("utf-8"))
                    sent = True
                finally:
                    os.close(fd)
            except Exception:
                sent = False
        if not sent:
            try:
                with socket.create_connection((MC_HOST, RCON_PORT), timeout=6.0) as sock:
                    sock.settimeout(6.0)
                    rid, _, _ = _rcon_send(sock, 1, 3, RCON_PASSWORD)
                    if rid == -1:
                        return {"ok": False, "stdout": "", "stderr": "RCON-autentisering feilet"}
                    _rcon_send(sock, 2, 2, cleaned)
            except Exception as exc:
                return {"ok": False, "stdout": "", "stderr": str(exc)}
        time.sleep(1.3)
        after_logs = get_container_logs(MC_CONTAINER, tail=300).get("stdout", "").splitlines()
        diff_lines = after_logs[len(before_logs):] if len(after_logs) > len(before_logs) else after_logs[-12:]
        clean_lines = [
            ln for ln in diff_lines
            if "Thread RCON Client" not in ln and "RCON Listener" not in ln
        ]
        return {"ok": True, "stdout": "\n".join(clean_lines).strip() or "(sendt til konsollen)", "stderr": ""}

    try:
        with socket.create_connection((MC_HOST, RCON_PORT), timeout=8.0) as sock:
            sock.settimeout(8.0)
            rid, _, _ = _rcon_send(sock, 1, 3, RCON_PASSWORD)
            if rid == -1:
                return {"ok": False, "stdout": "", "stderr": "RCON-autentisering feilet"}
            _, _, resp = _rcon_send(sock, 2, 2, cleaned)
            return {"ok": True, "stdout": strip_ansi(resp).strip(), "stderr": ""}
    except Exception as exc:
        return {"ok": False, "stdout": "", "stderr": str(exc)}


# ---------------------------------------------------------------------------
# System Info, Player History, Join-MOTD & Backups
# ---------------------------------------------------------------------------
def get_host_metrics() -> tuple[dict, str, str]:
    # Disk usage
    try:
        du = shutil.disk_usage(MC_DATA_DIR if MC_DATA_DIR.exists() else "/")
        used_gb = (du.total - du.free) / (1024**3)
        total_gb = du.total / (1024**3)
        perc = f"{(used_gb / total_gb * 100):.0f}%" if total_gb > 0 else "–"
        disk = {"size": f"{total_gb:.0f}G", "used": f"{used_gb:.0f}G", "avail": f"{du.free / (1024**3):.0f}G", "perc": perc}
    except Exception:
        disk = {"size": "–", "used": "–", "avail": "–", "perc": "–"}

    # Host RAM from /proc/meminfo
    host_mem = "–"
    try:
        info = {}
        for ln in Path("/proc/meminfo").read_text().splitlines():
            parts = ln.split(":")
            if len(parts) == 2:
                info[parts[0].strip()] = int(parts[1].strip().split()[0])
        total_k = info.get("MemTotal", 0)
        avail_k = info.get("MemAvailable", 0)
        if total_k > 0:
            host_mem = f"{(total_k - avail_k) / (1024**2):.1f}Gi / {total_k / (1024**2):.1f}Gi"
    except Exception:
        pass

    # Host uptime from /proc/uptime
    uptime_s = "–"
    try:
        sec = int(float(Path("/proc/uptime").read_text().split()[0]))
        days, rem = divmod(sec, 86400)
        hrs, rem = divmod(rem, 3600)
        mins = rem // 60
        parts = []
        if days:
            parts.append(f"{days}d")
        if hrs:
            parts.append(f"{hrs}t")
        parts.append(f"{mins}m")
        uptime_s = "up " + " ".join(parts)
    except Exception:
        pass

    return disk, host_mem, uptime_s


def get_overview() -> dict:
    try:
        status, clist = docker_api("GET", "/containers/json?all=1", timeout=8.0)
        containers = []
        if status == 200 and isinstance(clist, list):
            by_name = {}
            for c in clist:
                names = [n.lstrip("/") for n in c.get("Names", [])]
                for n in names:
                    if n in ALLOWED_CONTAINERS:
                        by_name[n] = c
            for cname in ALLOWED_CONTAINERS:
                c = by_name.get(cname)
                if not c:
                    continue
                state = c.get("State", "unknown")
                st = get_container_stats(cname) if state == "running" else {"cpu": "0%", "mem": "0 MiB", "mem_perc": "0%"}
                containers.append({
                    "name": cname,
                    "status": c.get("Status", state),
                    "state": state,
                    **st,
                })
    except Exception as exc:
        return {"ok": False, "error": f"Docker Socket feil: {exc}"}

    disk, host_mem, uptime = get_host_metrics()
    players = ping_minecraft()

    # Latest backup info
    latest_backup = get_latest_backup_info()

    return {
        "ok": True,
        "server_address": SERVER_ADDRESS,
        "site_url": f"https://{SITE_DOMAIN}" if SITE_DOMAIN and not SITE_DOMAIN.startswith(":") else "",
        "disk": disk,
        "host_mem": host_mem,
        "uptime": uptime,
        "players": players,
        "containers": containers,
        "latest_backup": latest_backup if latest_backup.get("ok") else None,
    }


def get_player_history() -> dict:
    try:
        uc_path = MC_DATA_DIR / "usercache.json"
        names: dict[str, str] = {}
        if uc_path.exists():
            for e in json.loads(uc_path.read_text(encoding="utf-8")):
                if e.get("uuid") and e.get("name"):
                    names[e["uuid"].lower()] = e["name"]

        stats_dir = MC_DATA_DIR / "world" / "players" / "stats"
        if not stats_dir.exists():
            stats_dir = MC_DATA_DIR / "world" / "stats"

        players = []
        if stats_dir.exists():
            for sf in stats_dir.glob("*.json"):
                uid = sf.stem.lower()
                try:
                    data = json.loads(sf.read_text(encoding="utf-8"))
                    custom = data.get("stats", {}).get("minecraft:custom", {})
                    ticks = custom.get("minecraft:play_time", custom.get("minecraft:play_one_minute", 0))
                    deaths = custom.get("minecraft:deaths", 0)
                    joins = custom.get("minecraft:leave_game", 0)
                except Exception:
                    ticks, deaths, joins = 0, 0, 0
                players.append({
                    "uuid": uid,
                    "name": names.get(uid, uid[:8]),
                    "minutes": round(ticks / 1200.0, 1),
                    "deaths": deaths,
                    "joins": joins,
                    "last_seen": int(sf.stat().st_mtime),
                })

        players.sort(key=lambda x: x["minutes"], reverse=True)
        return {"ok": True, "players": players}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "players": []}


def _chown_mc(path: Path) -> None:
    try:
        os.chown(path, 1000, 1000)
    except Exception:
        pass


def get_join_motd() -> dict:
    cfg_path = MC_DATA_DIR / "config" / "drita-motd.json"
    if not cfg_path.exists():
        return {"ok": True, "enabled": True, "title": "Velkommen til Drita SMP!", "lines": []}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return {
            "ok": True,
            "enabled": bool(data.get("enabled", True)),
            "title": data.get("title", "Velkommen til Drita SMP!"),
            "lines": data.get("lines", []),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def save_join_motd(cfg: dict) -> dict:
    clean_cfg = {
        "enabled": bool(cfg.get("enabled", True)),
        "title": str(cfg.get("title", "Velkommen til Drita SMP!")).strip(),
        "lines": [str(ln).strip() for ln in cfg.get("lines", []) if str(ln).strip()],
    }
    try:
        cfg_file = MC_DATA_DIR / "config" / "drita-motd.json"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps(clean_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        _chown_mc(cfg_file)

        dp = MC_DATA_DIR / "world" / "datapacks" / "drita_motd"
        fn_dir = dp / "data" / "drita_motd" / "function"
        tag_dir = dp / "data" / "minecraft" / "tags" / "function"
        fn_dir.mkdir(parents=True, exist_ok=True)
        tag_dir.mkdir(parents=True, exist_ok=True)

        if not (dp / "pack.mcmeta").exists():
            (dp / "pack.mcmeta").write_text(
                json.dumps({"pack": {"description": "Drita SMP - Join MOTD", "pack_format": 101, "min_format": [82, 0], "max_format": [120, 0]}}, indent=2),
                encoding="utf-8",
            )
            (tag_dir / "load.json").write_text(json.dumps({"values": ["drita_motd:load"]}, indent=2), encoding="utf-8")
            (tag_dir / "tick.json").write_text(json.dumps({"values": ["drita_motd:tick"]}, indent=2), encoding="utf-8")
            (fn_dir / "load.mcfunction").write_text(
                "scoreboard objectives add drita_leave minecraft.custom:minecraft.leave_game\n"
                "scoreboard objectives add drita_motd_delay dummy\n",
                encoding="utf-8",
            )
            (fn_dir / "tick.mcfunction").write_text(
                "execute as @a[tag=!drita_motd_seen] run function drita_motd:queue_join\n"
                "execute as @a[scores={drita_leave=1..}] run function drita_motd:queue_join\n"
                "execute as @a[scores={drita_motd_delay=1..}] run scoreboard players remove @s drita_motd_delay 1\n"
                "execute as @a[scores={drita_motd_delay=0}] run function drita_motd:deliver\n",
                encoding="utf-8",
            )
            (fn_dir / "queue_join.mcfunction").write_text(
                "tag @s add drita_motd_seen\n"
                "scoreboard players set @s drita_leave 0\n"
                "scoreboard players set @s drita_motd_delay 30\n",
                encoding="utf-8",
            )
            (fn_dir / "deliver.mcfunction").write_text(
                "scoreboard players reset @s drita_motd_delay\n"
                "function drita_motd:show\n",
                encoding="utf-8",
            )

        out = []
        if clean_cfg["enabled"]:
            bar = {"text": "══════════════════════════════════════════════", "color": "#10b981"}
            out.append(f'tellraw @s {json.dumps(bar, ensure_ascii=False)}')
            out.append(f'tellraw @s {json.dumps({"text": "✦  " + clean_cfg["title"] + "  ✦", "color": "#f5c56b", "bold": True}, ensure_ascii=False)}')
            out.append('tellraw @s {"text":""}')
            for ln in clean_cfg["lines"]:
                obj = {"text": " • ", "color": "#34d399", "extra": [{"text": ln, "color": "#f2fbf7"}]}
                out.append(f'tellraw @s {json.dumps(obj, ensure_ascii=False)}')
            out.append('tellraw @s {"text":""}')
            out.append(f'tellraw @s {json.dumps(bar, ensure_ascii=False)}')
        else:
            out.append("# Join-MOTD deaktivert")

        (fn_dir / "show.mcfunction").write_text("\n".join(out) + "\n", encoding="utf-8")
        for p in dp.rglob("*"):
            _chown_mc(p)
        _chown_mc(dp)

        res = run_rcon("reload")
        return {"ok": res["ok"], "stdout": res["stdout"] or "Lagret og lastet inn på nytt!", "stderr": res["stderr"]}
    except Exception as exc:
        return {"ok": False, "stdout": "", "stderr": str(exc)}


def get_latest_backup_info() -> dict:
    if not BACKUPS_DIR.exists():
        return {"ok": False, "error": "Backup-mappen finnes ikke."}
    files = [
        p for p in BACKUPS_DIR.iterdir()
        if p.is_file() and (p.name.endswith(".tar.gz") or p.name.endswith(".tgz"))
    ]
    if not files:
        return {"ok": False, "error": "Ingen backup-filer funnet ennå."}
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    newest = files[0]
    st = newest.stat()
    size_gb = st.st_size / (1024**3)
    return {
        "ok": True,
        "path": str(newest),
        "name": newest.name,
        "size": st.st_size,
        "size_fmt": f"{size_gb:.2f} GB" if size_gb >= 1 else f"{st.st_size / (1024**2):.0f} MB",
        "mtime": int(st.st_mtime),
    }


# ---------------------------------------------------------------------------
# Mobile-First PWA HTML (Login + Dashboard)
# ---------------------------------------------------------------------------
MANIFEST_JSON = json.dumps(
    {
        "name": "Drita SMP Admin",
        "short_name": "Drita Admin",
        "start_url": "./",
        "display": "standalone",
        "background_color": "#06100e",
        "theme_color": "#06100e",
        "icons": [
            {"src": "./icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
        ],
    },
    indent=2,
)

LOGIN_HTML = r"""<!DOCTYPE html>
<html lang="no">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="theme-color" content="#06100e" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="robots" content="noindex, nofollow" />
<title>Drita SMP – Admin Login</title>
<link rel="manifest" href="./manifest.json" />
<link rel="icon" type="image/png" href="./icon.png" />
<link rel="apple-touch-icon" href="./icon.png" />
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    padding: 20px; font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
    background: radial-gradient(circle at 20% 0%, #11382d 0%, #06100e 60%);
    color: #effcf7;
  }
  .box {
    width: 100%; max-width: 390px; padding: 30px 26px; border-radius: 20px;
    background: rgba(12, 29, 25, 0.88); border: 1px solid rgba(110, 231, 183, 0.22);
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55); text-align: center;
  }
  .logo {
    width: 86px; height: 86px; border-radius: 20px; margin-bottom: 14px;
    border: 2px solid rgba(245, 197, 107, 0.42);
    box-shadow: 0 10px 30px rgba(0,0,0,0.5);
  }
  h1 { margin: 0 0 6px; font-size: 22px; }
  p { margin: 0 0 22px; font-size: 13px; color: #93b8aa; }
  input {
    width: 100%; padding: 13px 14px; border-radius: 12px; font-size: 16px;
    background: rgba(5, 14, 12, 0.85); border: 1px solid rgba(110, 231, 183, 0.24);
    color: #fff; outline: none; margin-bottom: 12px;
  }
  input:focus { border-color: #34d399; }
  button {
    width: 100%; padding: 13px; border-radius: 12px; border: none; font-size: 15px; font-weight: 700;
    background: linear-gradient(135deg, #34d399, #059669); color: #051610; cursor: pointer;
  }
  button:hover { filter: brightness(1.08); }
  .err { margin-top: 12px; color: #fca5a5; font-size: 13px; min-height: 18px; }
</style>
</head>
<body>
  <div class="box">
    <img class="logo" src="./icon.png" alt="Drita SMP" />
    <h1>Drita SMP Admin</h1>
    <p>Logg inn for å styre serveren fra mobil eller PC</p>
    <form id="login-form">
      <input type="password" id="pw" placeholder="Admin-passord" autocomplete="current-password" required autofocus />
      <button type="submit" id="btn">Logg inn</button>
    </form>
    <div class="err" id="err"></div>
  </div>
<script>
document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("btn");
  const err = document.getElementById("err");
  btn.disabled = true; err.textContent = "";
  try {
    const res = await fetch("./api/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: document.getElementById("pw").value})
    });
    const data = await res.json();
    if (res.ok && data.ok) {
      window.location.reload();
    } else {
      err.textContent = data.error || "Feil passord";
      btn.disabled = false;
    }
  } catch {
    err.textContent = "Tilkoblingsfeil";
    btn.disabled = false;
  }
});
</script>
</body>
</html>
"""

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="no">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="theme-color" content="#06100e" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="robots" content="noindex, nofollow" />
<title>Drita SMP – Admin Dashboard</title>
<link rel="manifest" href="./manifest.json" />
<link rel="icon" type="image/png" href="./icon.png" />
<link rel="apple-touch-icon" href="./icon.png" />
<style>
  :root {
    --bg: #06100e;
    --card: rgba(12, 29, 25, 0.88);
    --border: rgba(110, 231, 183, 0.16);
    --text: #effcf7;
    --muted: #93b8aa;
    --emerald: #34d399;
    --red: #f87171;
    --gold: #f5c56b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
    background: radial-gradient(circle at 15% 0%, #11342a 0%, var(--bg) 55%),
                radial-gradient(circle at 90% 10%, #262111 0%, transparent 40%);
    color: var(--text);
    min-height: 100vh;
    padding-bottom: env(safe-area-inset-bottom, 20px);
  }
  .wrap { max-width: 1240px; margin: 0 auto; padding: 14px; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding: 14px 16px; margin-bottom: 14px;
    background: var(--card); border: 1px solid var(--border); border-radius: 16px;
    backdrop-filter: blur(12px);
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .brand img { width: 46px; height: 46px; border-radius: 12px; border: 2px solid rgba(245,197,107,0.35); }
  .brand h1 { margin: 0; font-size: 18px; }
  .brand .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .top-links { display: flex; flex-wrap: wrap; gap: 7px; }
  .btn {
    appearance: none; border: 1px solid var(--border); background: rgba(255,255,255,0.06);
    color: var(--text); padding: 10px 13px; border-radius: 10px; font-size: 13px; font-weight: 600;
    cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 6px;
    transition: all 0.15s ease; touch-action: manipulation;
  }
  .btn:hover { background: rgba(52, 211, 153, 0.16); border-color: rgba(52, 211, 153, 0.45); }
  .btn:active { transform: scale(0.97); }
  .btn-green { background: rgba(52, 211, 153, 0.18); border-color: rgba(52, 211, 153, 0.42); color: #c8ffe7; }
  .btn-red { background: rgba(248, 113, 113, 0.16); border-color: rgba(248, 113, 113, 0.42); color: #fee2e2; }
  .btn-gold { background: rgba(245, 197, 107, 0.16); border-color: rgba(245, 197, 107, 0.42); color: #fef3c7; }
  .btn-ice { background: rgba(45, 212, 191, 0.16); border-color: rgba(45, 212, 191, 0.42); color: #ccfbf1; }

  .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 14px; }
  .grid-2 { display: grid; grid-template-columns: 1.1fr 1fr; gap: 14px; margin-bottom: 14px; }
  @media (max-width: 860px) { .grid-2 { grid-template-columns: 1fr; } }

  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 16px;
    padding: 15px 16px; backdrop-filter: blur(10px);
  }
  .card h2 {
    margin: 0 0 11px 0; font-size: 13px; text-transform: uppercase; letter-spacing: 0.7px;
    color: var(--emerald); display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;
  }
  .stat-val { font-size: 21px; font-weight: 700; margin-bottom: 3px; }
  .stat-sub { font-size: 12px; color: var(--muted); }

  .container-row {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;
    padding: 9px 10px; border-radius: 10px; background: rgba(0,0,0,0.24); margin-bottom: 7px; font-size: 13px;
  }
  .container-row:last-child { margin-bottom: 0; }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; margin-right: 7px; }
  .dot.up { background: var(--emerald); box-shadow: 0 0 8px var(--emerald); }
  .dot.down { background: var(--red); box-shadow: 0 0 8px var(--red); }
  .pill { font-size: 11px; padding: 3px 8px; border-radius: 999px; background: rgba(255,255,255,0.08); color: var(--muted); }

  .btn-group { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 11px; }
  .btn-group:last-child { margin-bottom: 0; }
  .label-sm { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.7px; margin: 11px 0 6px; }

  .input-row { display: flex; gap: 8px; margin-bottom: 10px; }
  input[type="text"], select, textarea {
    flex: 1; background: rgba(0,0,0,0.38); border: 1px solid var(--border); color: var(--text);
    padding: 10px 12px; border-radius: 10px; font-size: 14px; outline: none; font-family: inherit;
  }
  input[type="text"]:focus, select:focus, textarea:focus { border-color: var(--emerald); }

  .console-out, .log-box {
    background: #040b09; border: 1px solid rgba(110, 231, 183, 0.14); border-radius: 12px;
    padding: 11px; font-family: ui-monospace, 'Cascadia Code', Consolas, monospace; font-size: 12px;
    line-height: 1.45; white-space: pre-wrap; word-break: break-word; overflow-y: auto;
  }
  .console-out { height: 200px; color: #c7f9e5; margin-bottom: 10px; }
  .log-box { height: 320px; color: #b6d8cb; }
  .toast {
    position: fixed; bottom: 20px; left: 50%; transform: translate(-50%, 14px);
    background: #0a231c; border: 1px solid var(--emerald); color: var(--text);
    padding: 11px 16px; border-radius: 999px; font-size: 13px; font-weight: 600;
    box-shadow: 0 12px 30px rgba(0,0,0,0.55); opacity: 0; transition: all 0.2s ease;
    pointer-events: none; z-index: 99; max-width: 92vw; text-align: center;
  }
  .toast.show { opacity: 1; transform: translate(-50%, 0); }
  .player-chip {
    display: inline-block; padding: 3px 9px; margin: 2px 4px 2px 0; border-radius: 999px;
    background: rgba(52, 211, 153, 0.18); border: 1px solid rgba(52, 211, 153, 0.36);
    color: #d1fae5; font-size: 12px; cursor: pointer;
  }
  @media (max-width: 540px) {
    .btn { padding: 9px 11px; font-size: 12px; }
    .brand h1 { font-size: 16px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <img src="./icon.png" alt="Drita SMP" />
      <div>
        <h1>Drita SMP – Admin</h1>
        <div class="sub" id="sub-host">Kobler til server...</div>
      </div>
    </div>
    <div class="top-links">
      <a class="btn btn-ice" href="/" target="_blank">🌐 Nettside</a>
      <a class="btn btn-gold" href="/map/" target="_blank">🗺️ 3D-kart</a>
      <button class="btn btn-green" onclick="refreshAll()">🔄 Oppdater</button>
      <button class="btn btn-red" onclick="logout()">🚪 Logg ut</button>
    </div>
  </header>

  <div class="grid-4">
    <div class="card">
      <h2>Spillere pålogget</h2>
      <div class="stat-val" id="stat-players">–</div>
      <div class="stat-sub" id="stat-player-list">Laster...</div>
    </div>
    <div class="card">
      <h2>Minecraft RAM &amp; CPU</h2>
      <div class="stat-val" id="stat-mc-mem">–</div>
      <div class="stat-sub" id="stat-mc-cpu">CPU: –</div>
    </div>
    <div class="card">
      <h2>Server Disk &amp; RAM</h2>
      <div class="stat-val" id="stat-disk">–</div>
      <div class="stat-sub" id="stat-host-mem">Vert-RAM: –</div>
    </div>
    <div class="card">
      <h2>Oppetid &amp; Backup</h2>
      <div class="stat-val" style="font-size:17px" id="stat-uptime">–</div>
      <div class="stat-sub" id="stat-backup">Sjekker siste backup...</div>
    </div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>Server-styring &amp; Hurtigknapper</h2>

      <div class="label-sm">Drift &amp; Backup</div>
      <div class="btn-group">
        <button class="btn btn-gold" onclick="doAction('restart', 'Starter Minecraft på nytt...')">🔄 Restart MC</button>
        <button class="btn btn-green" onclick="doAction('start', 'Starter Minecraft...')">▶️ Start MC</button>
        <button class="btn btn-red" onclick="doAction('stop', 'Stopper Minecraft...', true)">⏹️ Stopp MC</button>
        <button class="btn" onclick="doAction('backup', 'Starter manuell backup nå...')">💾 Ta Backup</button>
        <a class="btn btn-green" href="./api/download-backup" onclick="showToast('Starter nedlasting av siste backup...')">📥 Last ned Backup</a>
      </div>

      <div class="label-sm">Årstider (Serene Seasons)</div>
      <div class="btn-group">
        <button class="btn" onclick="sendRcon('season get')">📅 Vis årstid</button>
        <button class="btn btn-green" onclick="sendRcon('season set early_spring')">🌱 Vår</button>
        <button class="btn btn-gold" onclick="sendRcon('season set mid_summer')">☀️ Sommer</button>
        <button class="btn" onclick="sendRcon('season set mid_autumn')">🍂 Høst</button>
        <button class="btn btn-ice" onclick="sendRcon('season set mid_winter')">❄️ Vinter</button>
      </div>

      <div class="label-sm">Chunky, BlueMap &amp; Ytelse</div>
      <div class="btn-group">
        <button class="btn" onclick="sendRcon('chunky progress')">🗺️ Chunky Status</button>
        <button class="btn" onclick="sendRcon('chunky pause')">⏸️ Pause Chunky</button>
        <button class="btn" onclick="sendRcon('chunky continue')">▶️ Fortsett</button>
        <button class="btn" onclick="sendRcon('bluemap')">🌍 BlueMap</button>
        <button class="btn" onclick="sendRcon('bluemap reload')">♻️ BlueMap Reload</button>
        <button class="btn" onclick="sendRcon('spark tps')">⚡ Spark TPS</button>
        <button class="btn" onclick="sendRcon('spark health')">🩺 Spark Health</button>
      </div>

      <div class="label-sm">Verden &amp; Whitelist</div>
      <div class="btn-group">
        <button class="btn" onclick="sendRcon('time set day')">☀️ Dag</button>
        <button class="btn" onclick="sendRcon('time set night')">🌙 Natt</button>
        <button class="btn" onclick="sendRcon('weather clear')">🌤️ Klarvær</button>
        <button class="btn" onclick="sendRcon('weather rain')">🌧️ Regn / Vær</button>
        <button class="btn" onclick="sendRcon('save-all')">💾 Save-All</button>
        <button class="btn btn-green" onclick="sendRcon('whitelist off')">🔓 Whitelist AV</button>
        <button class="btn btn-red" onclick="sendRcon('whitelist on')">🔒 Whitelist PÅ</button>
      </div>

      <div class="label-sm">Send melding i Minecraft-chat (/say)</div>
      <div class="input-row">
        <input type="text" id="say-input" placeholder="F.eks: Serveren restartes om 2 minutter!" onkeydown="if(event.key==='Enter') sendSay()" />
        <button class="btn btn-ice" onclick="sendSay()">📢 Send</button>
      </div>

      <div class="label-sm">Spiller-handlinger</div>
      <div class="input-row">
        <input type="text" id="player-input" placeholder="Minecraft-brukernavn..." />
      </div>
      <div class="btn-group">
        <button class="btn btn-gold" onclick="playerCmd('op')">👑 Gi OP</button>
        <button class="btn" onclick="playerCmd('deop')">Fjern OP</button>
        <button class="btn btn-green" onclick="playerCmd('whitelist add')">➕ Whitelist</button>
        <button class="btn btn-red" onclick="playerCmd('kick')">👢 Kick</button>
        <button class="btn btn-red" onclick="playerCmd('ban', true)">🔨 Ban</button>
      </div>
    </div>

    <div class="card">
      <h2>Containere &amp; RCON-konsoll</h2>
      <div id="containers-list" style="margin-bottom:14px;">Laster containere...</div>

      <div class="label-sm">Konsoll</div>
      <div class="console-out" id="console-out">Klar! Skriv en Minecraft-kommando under (uten /), f.eks. "list", "season get" eller "spark tps".</div>
      <div class="input-row" style="margin-bottom:0;">
        <input type="text" id="rcon-input" placeholder="Kommando, f.eks: season get" onkeydown="handleRconKey(event)" />
        <button class="btn btn-ice" onclick="submitRconInput()">Kjør</button>
      </div>
    </div>
  </div>

  <div class="card" style="margin-bottom:14px;">
    <h2>
      <span>📢 Velkomstmelding ved innlogging (Join-MOTD)</span>
      <label style="font-size:12px; color:var(--muted); text-transform:none; letter-spacing:0; display:flex; align-items:center; gap:6px; cursor:pointer;">
        <input type="checkbox" id="motd-enabled" checked /> Aktiv
      </label>
    </h2>
    <div class="input-row">
      <input type="text" id="motd-title" placeholder="Overskrift..." />
    </div>
    <textarea id="motd-lines" rows="4" style="width:100%; resize:vertical; margin-bottom:10px;" placeholder="Én melding per linje..."></textarea>
    <div class="btn-group" style="margin-bottom:0;">
      <button class="btn btn-green" onclick="saveMotd()">💾 Lagre &amp; Aktiver</button>
      <button class="btn btn-gold" onclick="sendRcon('execute as @a run function drita_motd:show')">📣 Send til påloggede nå</button>
    </div>
  </div>

  <div class="card" style="margin-bottom:14px;">
    <h2>
      <span>Spillerhistorikk &amp; Spilletid</span>
      <button class="btn" style="padding:6px 10px; font-size:12px;" onclick="refreshPlayers()">🔄 Oppdater</button>
    </h2>
    <div id="player-history-box" style="overflow-x:auto;">Laster spillerhistorikk...</div>
  </div>

  <div class="card">
    <h2>
      <span>Live Server-logg</span>
      <span style="display:flex; gap:7px; align-items:center; flex-wrap:wrap;">
        <select id="log-container" onchange="refreshLogs()" style="padding:6px 9px; font-size:12px;">
          <option value="drita-smp">drita-smp (Minecraft)</option>
          <option value="drita-smp-backups">drita-smp-backups</option>
          <option value="drita-smp-web">drita-smp-web</option>
          <option value="drita-smp-caddy">drita-smp-caddy</option>
          <option value="drita-smp-admin">drita-smp-admin</option>
        </select>
        <input type="text" id="log-filter" placeholder="Filtrer..." oninput="renderLogs()" style="width:120px; padding:6px 9px; font-size:12px;" />
        <label style="font-size:12px; color:var(--muted); text-transform:none; letter-spacing:0; display:flex; align-items:center; gap:5px; cursor:pointer;">
          <input type="checkbox" id="hide-rcon" checked onchange="renderLogs()" /> Skjul RCON
        </label>
        <label style="font-size:12px; color:var(--muted); text-transform:none; letter-spacing:0; display:flex; align-items:center; gap:5px; cursor:pointer;">
          <input type="checkbox" id="auto-log" checked /> Auto
        </label>
        <button class="btn" style="padding:6px 10px; font-size:12px;" onclick="refreshLogs()">Hent</button>
      </span>
    </h2>
    <div class="log-box" id="log-box">Laster logg...</div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
let rawLogText = "";
let cmdHistory = [];
let histIdx = -1;
let latestOnlineNames = [];

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}

function appendConsole(cmd, text, isErr) {
  const box = document.getElementById("console-out");
  const ts = new Date().toLocaleTimeString("no-NO");
  box.textContent += `\n[${ts}] > ${cmd}\n${text || (isErr ? "(feil)" : "(OK)")}\n`;
  box.scrollTop = box.scrollHeight;
}

async function apiFetch(url, opts) {
  const res = await fetch(url, opts);
  if (res.status === 401) { window.location.reload(); return null; }
  return res.json();
}

async function apiPost(path, body) {
  return apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
}

async function logout() {
  await fetch("./api/logout", { method: "POST" });
  window.location.reload();
}

async function refreshOverview() {
  try {
    const d = await apiFetch("./api/overview");
    if (!d || !d.ok) return;
    document.getElementById("sub-host").textContent = `${d.server_address} • Sist oppdatert ${new Date().toLocaleTimeString("no-NO")}`;
    document.getElementById("stat-players").textContent = `${d.players.online} / ${d.players.max}`;
    latestOnlineNames = d.players.names || [];
    const pList = document.getElementById("stat-player-list");
    if (d.players.names.length) {
      pList.innerHTML = d.players.names.map(n => `<span class="player-chip" onclick="selectPlayer('${n.replace(/'/g, '')}')">${n}</span>`).join("");
    } else if (d.players.online > 0) {
      pList.textContent = `${d.players.online} pålogget`;
    } else {
      pList.textContent = "Ingen pålogget akkurat nå";
    }
    const mc = d.containers.find(c => c.name === "drita-smp");
    document.getElementById("stat-mc-mem").textContent = mc ? mc.mem : "OFFLINE";
    document.getElementById("stat-mc-cpu").textContent = mc ? `CPU: ${mc.cpu} • ${mc.status}` : "Ikke kjørende";
    document.getElementById("stat-disk").textContent = `${d.disk.used} / ${d.disk.size} (${d.disk.perc})`;
    document.getElementById("stat-host-mem").textContent = `Vert-RAM: ${d.host_mem}`;
    document.getElementById("stat-uptime").textContent = d.uptime;
    document.getElementById("stat-backup").textContent = d.latest_backup
      ? `Siste backup: ${d.latest_backup.size_fmt}`
      : "Ingen backup funnet";

    document.getElementById("containers-list").innerHTML = d.containers.map(c => {
      const up = c.state === "running";
      return `<div class="container-row">
        <div><span class="dot ${up ? 'up' : 'down'}"></span><strong>${c.name}</strong></div>
        <div style="display:flex; gap:5px; flex-wrap:wrap;">
          <span class="pill">${c.cpu}</span>
          <span class="pill">${c.mem}</span>
          <span class="pill">${c.status}</span>
        </div>
      </div>`;
    }).join("");
  } catch {}
}

async function refreshLogs() {
  const container = document.getElementById("log-container").value;
  try {
    const d = await apiFetch(`./api/logs?container=${encodeURIComponent(container)}&tail=200`);
    if (!d) return;
    rawLogText = d.stdout || d.stderr || "(tom logg)";
    renderLogs();
  } catch {}
}

function renderLogs() {
  const box = document.getElementById("log-box");
  const filter = document.getElementById("log-filter").value.trim().toLowerCase();
  const hideRcon = document.getElementById("hide-rcon").checked;
  const wasAtBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  let lines = rawLogText.split("\n");
  if (hideRcon) lines = lines.filter(l => !l.includes("Thread RCON Client") && !l.includes("RCON Listener"));
  if (filter) lines = lines.filter(l => l.toLowerCase().includes(filter));
  box.textContent = lines.join("\n") || "(ingen logglinjer etter filter)";
  if (wasAtBottom) box.scrollTop = box.scrollHeight;
}

async function sendRcon(cmd) {
  showToast("Kjører: /" + cmd);
  const res = await apiPost("./api/rcon", { command: cmd });
  if (!res) return;
  appendConsole("/" + cmd, res.stdout || res.stderr, !res.ok);
  setTimeout(refreshLogs, 500);
}

function submitRconInput() {
  const inp = document.getElementById("rcon-input");
  const cmd = inp.value.trim();
  if (!cmd) return;
  cmdHistory.unshift(cmd); histIdx = -1; inp.value = "";
  sendRcon(cmd);
}

function handleRconKey(e) {
  const inp = document.getElementById("rcon-input");
  if (e.key === "Enter") submitRconInput();
  else if (e.key === "ArrowUp" && cmdHistory.length) { histIdx = Math.min(histIdx + 1, cmdHistory.length - 1); inp.value = cmdHistory[histIdx]; }
  else if (e.key === "ArrowDown") { histIdx = Math.max(histIdx - 1, -1); inp.value = histIdx === -1 ? "" : cmdHistory[histIdx]; }
}

function sendSay() {
  const inp = document.getElementById("say-input");
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = "";
  sendRcon("say " + msg);
}

function selectPlayer(name) {
  document.getElementById("player-input").value = name;
  showToast("Valgte spiller: " + name);
}

function playerCmd(baseCmd, askConfirm) {
  const name = document.getElementById("player-input").value.trim();
  if (!name) { showToast("Skriv inn et Minecraft-brukernavn først!"); return; }
  if (askConfirm && !confirm(`Er du sikker på at du vil kjøre "/${baseCmd} ${name}"?`)) return;
  sendRcon(`${baseCmd} ${name}`);
}

async function doAction(action, msg, askConfirm) {
  if (askConfirm && !confirm("Er du sikker på at du vil utføre denne handlingen?")) return;
  showToast(msg);
  const res = await apiPost("./api/action", { action });
  if (!res) return;
  appendConsole("ACTION: " + action, res.stdout || res.stderr, !res.ok);
  setTimeout(refreshOverview, 1800);
  setTimeout(refreshLogs, 2200);
}

function fmtPlaytime(mins) {
  const h = Math.floor(mins / 60);
  const m = Math.round(mins % 60);
  return h > 0 ? `${h}t ${m}m` : `${m}m`;
}

async function refreshPlayers() {
  try {
    const d = await apiFetch("./api/players");
    const box = document.getElementById("player-history-box");
    if (!d || !d.ok || !d.players.length) {
      box.innerHTML = "<span class='stat-sub'>Ingen spillerdata funnet ennå.</span>";
      return;
    }
    const onlineSet = new Set(latestOnlineNames.map(x => x.toLowerCase()));
    const rows = d.players.map(p => {
      const isOn = onlineSet.has(p.name.toLowerCase());
      const dt = new Date(p.last_seen * 1000).toLocaleString("no-NO", { dateStyle: "short", timeStyle: "short" });
      return `<tr style="border-bottom:1px solid rgba(110,231,183,0.1);">
        <td style="padding:8px 10px;"><span class="dot ${isOn ? 'up' : 'down'}" style="width:8px;height:8px;"></span><strong style="cursor:pointer;color:#d1fae5;" onclick="selectPlayer('${p.name.replace(/'/g, '')}')">${p.name}</strong></td>
        <td style="padding:8px 10px;">${fmtPlaytime(p.minutes)}</td>
        <td style="padding:8px 10px;">${p.deaths}</td>
        <td style="padding:8px 10px;color:var(--muted);">${dt}</td>
      </tr>`;
    }).join("");
    box.innerHTML = `<table style="width:100%;border-collapse:collapse;font-size:13px;text-align:left;">
      <thead><tr style="color:var(--muted);font-size:11px;text-transform:uppercase;border-bottom:1px solid var(--border);">
        <th style="padding:6px 10px;">Spiller</th><th style="padding:6px 10px;">Spilletid</th>
        <th style="padding:6px 10px;">Dødsfall</th><th style="padding:6px 10px;">Sist aktiv</th>
      </tr></thead><tbody>${rows}</tbody></table>`;
  } catch {}
}

async function refreshMotd() {
  try {
    const d = await apiFetch("./api/motd");
    if (!d || !d.ok) return;
    document.getElementById("motd-enabled").checked = !!d.enabled;
    document.getElementById("motd-title").value = d.title || "";
    document.getElementById("motd-lines").value = (d.lines || []).join("\n");
  } catch {}
}

async function saveMotd() {
  const enabled = document.getElementById("motd-enabled").checked;
  const title = document.getElementById("motd-title").value.trim();
  const lines = document.getElementById("motd-lines").value.split("\n").map(s => s.trim()).filter(Boolean);
  showToast("Lagrer Join-MOTD...");
  const res = await apiPost("./api/motd", { enabled, title, lines });
  if (!res) return;
  appendConsole("JOIN-MOTD", res.stdout || res.stderr || "OK", !res.ok);
  showToast(res.ok ? "Join-MOTD lagret og aktivert!" : "Feil ved lagring");
}

function refreshAll() { refreshOverview(); refreshPlayers(); refreshMotd(); refreshLogs(); }
refreshAll();
setInterval(refreshOverview, 20000);
setInterval(() => { if (document.getElementById("auto-log").checked) refreshLogs(); }, 10000);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP Server
# ---------------------------------------------------------------------------
class AdminHandler(BaseHTTPRequestHandler):
    server_version = "DritaAdmin/2.0"

    def log_message(self, format: str, *args) -> None:
        return

    def _client_ip(self) -> str:
        xff = self.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0]

    def _is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _is_authenticated(self) -> bool:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return False
        morsel = jar.get(COOKIE_NAME)
        return bool(morsel and verify_session_token(morsel.value))

    def _send_common_headers(self) -> None:
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")

    def _send_json(self, obj: dict, status: int = 200, extra_headers: dict | None = None) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_common_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html: str, status: int = 200) -> None:
        raw = html.encode("utf-8")
        self.send_response(status)
        self._send_common_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 256 * 1024:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/health":
            self._send_json({"ok": True})
            return

        if path == "/manifest.json":
            raw = MANIFEST_JSON.encode("utf-8")
            self.send_response(200)
            self._send_common_headers()
            self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path in ("/icon.png", "/favicon.ico"):
            icon = MODPACKS_DIR / "icon.png"
            if not icon.is_file():
                self.send_error(404)
                return
            raw = icon.read_bytes()
            self.send_response(200)
            self._send_common_headers()
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(raw)
            return

        if path in ("/", "/index.html"):
            if not ADMIN_PASSWORD:
                self._send_html("<h1>Admin Panel deaktivert</h1><p>Sett ADMIN_PASSWORD i server/.env for å aktivere.</p>", 503)
                return
            self._send_html(DASHBOARD_HTML if self._is_authenticated() else LOGIN_HTML)
            return

        if not self._is_authenticated():
            self._send_json({"ok": False, "error": "Ikke innlogget"}, 401)
            return

        if path == "/api/overview":
            self._send_json(get_overview())
        elif path == "/api/players":
            self._send_json(get_player_history())
        elif path == "/api/motd":
            self._send_json(get_join_motd())
        elif path == "/api/logs":
            qs = parse_qs(parsed.query)
            container = qs.get("container", [MC_CONTAINER])[0]
            tail = min(max(int(qs.get("tail", ["200"])[0]), 20), 500)
            self._send_json(get_container_logs(container, tail=tail))
        elif path == "/api/download-backup":
            info = get_latest_backup_info()
            if not info.get("ok"):
                self._send_json(info, 404)
                return
            fpath = Path(info["path"])
            self.send_response(200)
            self._send_common_headers()
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Disposition", f'attachment; filename="{info["name"]}"')
            self.send_header("Content-Length", str(info["size"]))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                with fpath.open("rb") as fh:
                    while True:
                        chunk = fh.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/login":
            if not ADMIN_PASSWORD:
                self._send_json({"ok": False, "error": "ADMIN_PASSWORD er ikke satt på serveren"}, 503)
                return
            ip = self._client_ip()
            if is_rate_limited(ip):
                self._send_json({"ok": False, "error": "For mange feilede forsøk. Prøv igjen om 15 min."}, 429)
                return
            body = self._read_json()
            pw = str(body.get("password", ""))
            if hmac.compare_digest(pw, ADMIN_PASSWORD):
                clear_failed_attempts(ip)
                token = create_session_token()
                secure_flag = "; Secure" if self._is_https() else ""
                cookie = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}{secure_flag}"
                self._send_json({"ok": True}, 200, {"Set-Cookie": cookie})
            else:
                record_failed_attempt(ip)
                self._send_json({"ok": False, "error": "Feil passord"}, 401)
            return

        if path == "/api/logout":
            cookie = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
            self._send_json({"ok": True}, 200, {"Set-Cookie": cookie})
            return

        if not self._is_authenticated():
            self._send_json({"ok": False, "error": "Ikke innlogget"}, 401)
            return

        body = self._read_json()
        if path == "/api/rcon":
            self._send_json(run_rcon(str(body.get("command", ""))))
        elif path == "/api/motd":
            self._send_json(save_join_motd(body))
        elif path == "/api/action":
            self._send_json(docker_container_action(str(body.get("action", ""))))
        else:
            self.send_error(404)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), AdminHandler)
    print(f"[Drita Admin] Kjører på http://{HOST}:{PORT} (auth={'ON' if ADMIN_PASSWORD else 'DISABLED'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()

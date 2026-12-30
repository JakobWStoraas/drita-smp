<p align="center">
  <img src="dist/icon.png" alt="Drita SMP Logo" width="140" />
</p>

<h1 align="center">Drita SMP — Self-Hosted Minecraft Platform & Modpack Pipeline</h1>

<p align="center">
  A production-ready, self-hosted Minecraft Java Edition (<strong>26.3 Fabric</strong>) platform combining a reproducible <strong>Packwiz → Modrinth <code>.mrpack</code></strong> build pipeline, a <strong>zero-dependency Python web portal</strong>, a <strong>mobile-first PWA admin dashboard</strong> (Docker Engine Socket + native RCON/SLP), live <strong>BlueMap 3D rendering</strong>, automated backups, and automatic <strong>Caddy HTTPS</strong> — designed to run on ARM64 (Oracle Cloud Always Free) or any Linux VPS.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Minecraft-26.3%20Fabric-34d399?style=for-the-badge&logo=minecraft&logoColor=white" alt="Minecraft 26.3 Fabric" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/Python-3.12%20Stdlib-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Caddy-Auto%20HTTPS-1F88C0?style=for-the-badge&logo=caddy&logoColor=white" alt="Caddy Auto HTTPS" />
  <img src="https://img.shields.io/badge/Arch-ARM64%20%7C%20x86__64-f5c56b?style=for-the-badge" alt="ARM64 and x86_64" />
</p>

---

## Architecture Overview

Every service is containerized in a single [`docker-compose.yml`](server/docker-compose.yml) stack behind a Caddy reverse proxy, with zero external Python packages required across the web portal, mobile admin panel, and modpack build tooling.

```mermaid
flowchart LR
    MCClient["Minecraft Client<br/>(Modrinth App / Fabric)"] -->|TCP 25565 + Polymer AutoHost| MC
    MCClient -->|UDP 24454 Voice| MC
    Browser["Players & Admin<br/>(Desktop / Mobile PWA)"] -->|HTTPS 80/443| Caddy["drita-smp-caddy<br/>(Caddy 2 Auto-TLS)"]

    Caddy -->|"/"| Web["drita-smp-web<br/>(Python 3.12 Portal)"]
    Caddy -->|"/map/*"| MC["drita-smp<br/>(MC 26.3 Java 25 + BlueMap)"]
    Caddy -->|"/admin/*"| Admin["drita-smp-admin<br/>(Mobile PWA Control Panel)"]

    Web -->|TCP SLP 25565| MC
    Admin -->|Unix Socket API| DockerSock[("/var/run/docker.sock")]
    Admin -->|TCP RCON 25575 / SLP / Pipe| MC
    Backups["drita-smp-backups<br/>(itzg/mc-backup)"] -->|RCON Flush + Archive| MC
```

---

## Key Features

### 1. Reproducible Modpack Pipeline (`modpack/` + `scripts/build-mrpack.py`)
- **Declarative Packwiz Structure:** All 125+ mods, resource packs, and shaders are tracked as lightweight `.pw.toml` manifests pinned by SHA-512, SHA-1, and exact byte size.
- **Zero-Dependency Builder:** [`scripts/build-mrpack.py`](scripts/build-mrpack.py) automatically fetches missing Modrinth metadata via the Modrinth REST API, updates SHA-256 hashes in `index.toml` & `pack.toml`, and packages a 100% Modrinth-compliant `.mrpack` (zero unverified override JARs, ready for Modrinth Unlisted/Public hosting with 1-click client updates).
- **Curated Gameplay Stack (MC 26.3 Fabric):** *Serene Seasons* (4 dynamic seasons), *Sails and Airships* (block-based ships, submarines & airships), *Tectonic*, *Nullscape* (End overhaul), *Tom's Simple Storage*, *Macaw's Building Suite*, *Farmer's Delight*, *Simple Voice Chat*, *Universal Shops*, *Brewery*, *PolyDecorations* + *Polydex* (server-side Polymer with AutoHost), *Open Parties and Claims*, *Ledger*, *spark*, *Chunky*, *BlueMap*, plus *Sodium / Lithium / Iris / Distant Horizons / C2ME*.
- **Custom Server Datapack:** [`server/datapacks/drita-woodcutting-26.3.zip`](server/datapacks/drita-woodcutting-26.3.zip) adds 442 Stonecutter woodcutting recipes cleanly on the server side.

### 2. Zero-Dependency Public Web Portal (`web/`)
- Lightweight multi-threaded Python HTTP server (`http.server`) with no third-party dependencies.
- **Native Minecraft SLP Ping:** Implements the binary Minecraft Server List Ping handshake (`VarInt` framing) over TCP with a 15-second TTL cache to display live online status and player counts without touching RCON.
- **Automatic Modpack Distribution:** Dynamically inspects the latest `.mrpack` in `dist/` (reading version, mod count, and file size straight from `modrinth.index.json`) and supports linking directly to a Modrinth Unlisted/Public page (`MODRINTH_PACK_URL`) with direct `.mrpack` download fallback.
- **Responsive UI:** One-click server address copy, live BlueMap 3D map shortcut (`/map/`), keybind reference, and OpenGraph tags for clean link previews.

### 3. Mobile-First Admin Dashboard PWA (`admin/` + `scripts/drita-admin.py`)
- **Accessible Anywhere (Phone & Desktop):** Hosted at `https://<your-domain>/admin/` as an installable **Progressive Web App (PWA)** with `manifest.json` and touch icons (`Add to Home Screen` on iOS/Android).
- **Direct Docker Engine Socket Client:** Implements an HTTP-over-Unix-Socket client (`/var/run/docker.sock`) in pure Python stdlib to inspect container health, CPU/RAM stats, stream multiplexed container logs, start/stop/restart services, and trigger background backups — no Docker CLI or SSH keys inside the container.
- **Native RCON + Console Pipe:** Executes Minecraft commands directly over TCP RCON and routes async commands (`spark`, `bluemap`) through the container's FIFO console pipe.
- **Server Management Tools:** Live player playtime & death history (parsed from MC 26.3 `world/players/stats/`), live Join-MOTD datapack editor (reloads without restart), Serene Seasons controls, Chunky/BlueMap controls, and streaming `.tar.gz` world backup downloads straight to your browser.
- **Hardened Security:** Constant-time password verification (`hmac.compare_digest`), signed `HttpOnly; Secure; SameSite=Strict` HMAC-SHA256 session cookies, per-IP brute-force rate limiting (5 attempts / 15 min), strict container allowlist, and `noindex` headers.
- *(An optional local SSH-based desktop dashboard is also included in [`scripts/drita-admin.py`](scripts/drita-admin.py).)*

---

## Repository Structure

```text
.
├── admin/                  # Containerized mobile-first Admin PWA (Docker Socket + RCON)
│   └── server.py
├── dist/                   # Built Modrinth .mrpack output & brand icon
│   ├── Drita-SMP-2.0.1.mrpack
│   └── icon.png
├── modpack/                # Packwiz source (pack.toml, index.toml, *.pw.toml, configs)
│   ├── config/             # Pre-configured mod & server configs (Serene Seasons, Polymer, etc.)
│   ├── mods/               # Modrinth mod manifests
│   ├── resourcepacks/      # Resource pack manifests
│   └── shaderpacks/        # Shader manifests
├── scripts/
│   ├── build-mrpack.py     # Cross-platform .mrpack builder & SHA256 index updater
│   └── drita-admin.py      # Optional local SSH desktop admin dashboard
├── server/
│   ├── Caddyfile           # Automatic HTTPS reverse proxy (/, /map/*, /admin/*)
│   ├── docker-compose.yml  # Full 5-container stack (mc, backups, web, admin, caddy)
│   ├── .env.example        # Environment configuration template
│   ├── setup-oracle-server.sh # Ubuntu bootstrap & iptables/ufw firewall setup
│   └── datapacks/          # Server-side datapacks (442 woodcutting recipes)
└── web/                    # Public player portal & live Minecraft SLP status API
    ├── server.py
    └── static/             # HTML, CSS, JS frontend
```

---

## Self-Hosting Quickstart

Deploy the entire stack on **Oracle Cloud Always Free** (`VM.Standard.A1.Flex`, 4 ARM OCPU / 24 GB RAM) or any Linux VPS with Docker.

### 1. Provision a Server & Open Ports
Open the following inbound firewall rules on your cloud provider (e.g., Oracle VCN Security List / Hetzner Firewall):

| Port | Protocol | Service |
|---|---|---|
| `25565` | TCP | Minecraft Java Server (+ Polymer AutoHost) |
| `24454` | UDP | Simple Voice Chat (proximity audio) |
| `80` | TCP | HTTP (Caddy ACME challenge & HTTPS redirect) |
| `443` | TCP + UDP | HTTPS / HTTP3 (Web Portal, BlueMap 3D, Admin PWA) |

Point an **A-record** from your domain (e.g. `mc.yourdomain.com`) to your server's public IPv4 address.
> **Cloudflare DNS users:** Set the record to **DNS only** (grey cloud) so Minecraft TCP (`25565`) and Voice Chat UDP (`24454`) traffic are not blocked by Cloudflare's HTTP proxy.

### 2. Clone & Configure Environment
```bash
git clone https://github.com/JakobWStoraas/drita-jule-smp.git drita-smp
cd drita-smp/server
cp .env.example .env
nano .env
```

Set your credentials and domain inside `server/.env`:
```env
MC_MEMORY=12G
MC_OPS=YourMinecraftUsername
ENABLE_WHITELIST=false
RCON_PASSWORD=generate-a-strong-random-rcon-password
SITE_DOMAIN=mc.yourdomain.com
SERVER_ADDRESS=mc.yourdomain.com
MODRINTH_PACK_URL=
ADMIN_PASSWORD=generate-a-strong-random-admin-password
```

### 3. Bootstrap & Launch
```bash
chmod +x setup-oracle-server.sh
./setup-oracle-server.sh
```

The script installs Docker (if missing), configures `iptables`/`ufw`, and starts all 5 containers (`drita-smp`, `drita-smp-backups`, `drita-smp-web`, `drita-smp-admin`, `drita-smp-caddy`):

- **Player Portal:** `https://mc.yourdomain.com/`
- **Live 3D Map (BlueMap):** `https://mc.yourdomain.com/map/`
- **Mobile Admin PWA:** `https://mc.yourdomain.com/admin/` *(installable to your phone Home Screen)*

### 4. Optional: Server-Side Datapack & Chunk Pre-Generation
Once the world initializes (`sudo docker logs -f drita-smp`), copy the woodcutting datapack and pre-generate chunks around spawn with Chunky:

```bash
cp datapacks/drita-woodcutting-26.3.zip data/world/datapacks/
sudo chown 1000:1000 data/world/datapacks/drita-woodcutting-26.3.zip
sudo docker exec drita-smp rcon-cli reload

# Pre-generate a 4000-block radius around spawn
sudo docker exec drita-smp rcon-cli chunky radius 4000
sudo docker exec drita-smp rcon-cli chunky start
```

---

## Customizing the Modpack

Whenever you add/remove `.pw.toml` files in `modpack/` or edit configs in `modpack/config/`:

1. **Rebuild the `.mrpack` and Packwiz hashes** (requires only Python 3):
   ```bash
   python scripts/build-mrpack.py
   ```
2. **Test locally** by importing `dist/Drita-SMP-<version>.mrpack` into [Modrinth App](https://modrinth.com/app), or preview the web portal locally with:
   ```bash
   python web/server.py
   ```
3. **Deploy updates** by pushing to Git and pulling on your server:
   ```bash
   cd ~/drita-smp && git pull
   cd server && sudo docker compose up -d --force-recreate --remove-orphans
   ```
4. *(Optional)* Upload `dist/Drita-SMP-<version>.mrpack` to Modrinth as an **Unlisted** or **Public** modpack and set `MODRINTH_PACK_URL` in `server/.env` so players receive native 1-click updates directly inside Modrinth App.

---

## Security Considerations

- **No Secrets in Git:** `server/.env` and `scripts/admin-config.json` are strictly `.gitignore`d. Only sanitized `.example` templates are committed.
- **Disabled by Default:** The `/admin/` panel refuses all logins (`503`) unless `ADMIN_PASSWORD` is explicitly configured in `server/.env`.
- **Docker Socket Scoping:** The admin container validates every container target against an explicit allowlist and uses constant-time credential verification with IP-based brute-force protection.
- **Automated Backups:** `drita-smp-backups` performs RCON-flushed daily world snapshots with configurable retention (`PRUNE_BACKUPS_DAYS=3`) and supports on-demand streaming downloads via the Admin PWA for off-site archival.

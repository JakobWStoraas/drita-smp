#!/usr/bin/env bash
# ============================================================================
# Drita SMP — Automated Bootstrap for Ubuntu Linux (Oracle Cloud / Any VPS)
# Usage:
#   chmod +x setup-oracle-server.sh && ./setup-oracle-server.sh
# ============================================================================
set -euo pipefail

echo "🌲 Starting Drita SMP Server bootstrap (Minecraft 26.3 Fabric)..."

# 1. Install Docker & Git if missing
if ! command -v docker &> /dev/null; then
    echo "📦 Installing Docker..."
    sudo apt-get update -y
    sudo apt-get install -y ca-certificates curl gnupg git
    curl -fsSL https://get.docker.com | sudo sh
    sudo usermod -aG docker "$USER" || true
fi

# 2. Open required firewall ports (critical on Oracle Cloud Ubuntu images)
echo "🔓 Opening firewall ports: Minecraft (25565/tcp), Voice Chat (24454/udp), Web/HTTPS (80/443)..."
sudo iptables -I INPUT -p tcp --dport 25565 -j ACCEPT
sudo iptables -I INPUT -p udp --dport 24454 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo iptables -I INPUT -p udp --dport 443 -j ACCEPT
if command -v netfilter-persistent &> /dev/null; then
    sudo netfilter-persistent save || true
fi
if command -v ufw &> /dev/null; then
    sudo ufw allow 25565/tcp || true
    sudo ufw allow 24454/udp || true
    sudo ufw allow 80/tcp || true
    sudo ufw allow 443/tcp || true
    sudo ufw allow 443/udp || true
fi

# 3. Create .env from template if missing
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -f .env ]; then
    cp .env.example .env
    echo "⚠️  Created server/.env from template. Edit server/.env to set MC_OPS, RCON_PASSWORD, ADMIN_PASSWORD and SITE_DOMAIN!"
fi

# 4. Launch full Docker Compose stack
echo "🚀 Starting Minecraft, Backups, Web Portal, Mobile Admin Panel & Caddy HTTPS..."
sudo docker compose up -d

echo ""
echo "============================================================================"
echo "✅ Drita SMP stack is starting up!"
echo "============================================================================"
echo "🌐 Web Portal : https://<your-domain>/"
echo "🗺️ 3D Map     : https://<your-domain>/map/"
echo "📱 Admin PWA  : https://<your-domain>/admin/"
echo ""
echo "📌 Follow startup logs:"
echo "   sudo docker logs -f drita-smp"
echo "   sudo docker logs -f drita-smp-caddy"
echo ""
echo "📌 Optional: Pre-generate chunks with Chunky:"
echo "   sudo docker exec drita-smp rcon-cli chunky radius 4000"
echo "   sudo docker exec drita-smp rcon-cli chunky start"
echo "============================================================================"

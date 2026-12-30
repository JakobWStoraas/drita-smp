# 🌲 Drita SMP 2.0 — Forever World (Minecraft 26.3 Fabric)

Velkommen til repoet for **Drita SMP** – vår Forever World modpack, nettside (`https://mc.drita.no`), BlueMap 3D-kart (`https://mc.drita.no/map`) og server-infrastruktur for **Minecraft Java Edition 26.3 (Wilderness Bound)** på **Fabric** (`0.20.1`).

Prosjektet er bygget for å kunne redigeres sømløst på både **Mac** og **stasjonær PC (Windows)** via GitHub, og produserer en 100 % Modrinth-kompatibel `.mrpack`-fil (klar for **Unlisted**-publisering på Modrinth med 1-klikks oppdateringer i Modrinth App).

---

## 📁 Mappestruktur

- **[`dist/Drita-SMP-2.0.0.mrpack`](dist/Drita-SMP-2.0.0.mrpack)** – Den ferdige Modrinth-modpacken (v2.0.0 med Serene Seasons, Tom's Simple Storage, Macaw's Suite, Nullscape, Friends&Foes, Universal Shops, Brewery m.m.).
- **[`modpack/`](modpack/)** – Packwiz-prosjektet (`pack.toml`, `index.toml`, `mods/*.pw.toml`, `shaderpacks/*.pw.toml` og `config/`).
- **[`server/datapacks/drita-woodcutting-26.3.zip`](server/datapacks/drita-woodcutting-26.3.zip)** – Server-side datapack med 442 woodcutting-oppskrifter i Stonecutter.
- **[`web/`](web/)** – Nettsiden for `https://mc.drita.no` med live serverstatus, ett-klikks kopiering av serveradresse, Modrinth/direct `.mrpack`-nedlasting, 3D-kart, hurtigtaster og serverregler.
- **[`server/`](server/)** – Docker Compose-oppsett (`itzg/minecraft-server:java25` + `itzg/mc-backup` + nettside med Caddy HTTPS) for **Oracle Cloud Always Free** (PAYG, 0 kr/mnd).
- **[`scripts/build-mrpack.py`](scripts/build-mrpack.py)** – Kryssplattform Python-skript som gjenbygger `.mrpack`-filen når du endrer noe i `modpack/`.
- **[`scripts/drita-admin.py`](scripts/drita-admin.py)** – Lokalt Admin Dashboard for Windows/Mac over SSH (status, RCON, logs, Join-MOTD, Serene Seasons, og 1-klikks nedlasting av verdens-backup til PC).

---

## 🎮 Slik installerer du (og vennene dine) modpacken i Modrinth App

1. Åpne **Modrinth App** (på Mac eller PC).
2. Installer via Modrinth-linken på `https://mc.drita.no` (for 1-klikks automatisk oppdatering fremover), **eller** klikk `+` → **Import from file** og velg `dist/Drita-SMP-2.0.0.mrpack`.
3. Modrinth laster automatisk ned Minecraft `26.3`, Fabric `0.20.1`, alle mods, shaders og konfigurasjoner!

### Viktige Hurtigtaster i Spillet
- **VeinMiner (Malm-årer):** Fungerer automatisk når du miner malm med hakke (bruk `/veinminer toggle` for å skru av/på).
- **FallingTree (Trær):** Hugg nederste blokk på et tre med øks for å felle hele treet (hold **`Shift`** for én blokk).
- **Carry On (Løfte kister/dyr):** Hold **`Shift` + høyreklikk** med tomme hender.
- **Simple Voice Chat (Innstillinger & Mikrofon-test):** Trykk **`V`** inne i spillet.
- **Skru på/av Shaders (Complementary Reimagined):** Trykk **`K`** inne i spillet.
- **Verdenskart (Xaero's World Map):** Trykk **`M`** (høyreklikk for waypoints eller chunk-claims).
- **Ryggsekk (Traveler's Backpack):** Trykk **`B`**.
- **Zoom (Zoomify):** Hold inne **`C`** (scroll for mer zoom).
- **Effortless Building:** Trykk **`Alt`** for byggemenyen i Survival.

---

## 🌐 Forhåndsvise nettsiden lokalt

Du kan teste nettsiden lokalt på Windows eller Mac uten å installere noe ekstra (krever kun Python 3):
```bash
python web/server.py
```
Åpne deretter `http://localhost:8080` i nettleseren.

---

## 💻 Synkronisering mellom Mac og Stasjonær PC (GitHub)

Ikke bruk iCloud Drive på denne mappen – bruk **Git** (enten i terminalen eller via **GitHub Desktop**):

1. **Når du setter deg ved maskinen (Mac eller PC):**
   ```bash
   git pull
   ```
2. **Hvis du gjør endringer i `modpack/config/` eller legger til mods:**
   Kjør bygge-skriptet for å oppdatere `dist/Drita-Jule-SMP-1.0.0.mrpack`:
   ```bash
   python3 scripts/build-mrpack.py
   ```
3. **Lagre og send til den andre maskinen (og serveren):**
   ```bash
   git add .
   git commit -m "Oppdatert modpack"
   git push
   ```
4. **Oppdater på Oracle-serveren (oppdaterer både nettside-nedlastingen og serveren):**
   ```bash
   cd ~/drita-jule-smp && git pull
   cd server && sudo docker compose up -d
   ```

---

## ☁️ Slik setter du opp serveren og nettsiden gratis på Oracle Cloud ("Always Free")

Oracle Cloud gir deg en **VM.Standard.A1.Flex (ARM64)**-server med opptil **4 OCPU og 24 GB RAM helt gratis**.

### Steg 1: Opprett serveren hos Oracle Cloud (eller Hetzner Cloud)
1. Opprett en konto på [cloud.oracle.com](https://www.oracle.com/cloud/free/) (Velg hjemmeregion **Frankfurt** eller **Stockholm** for lavest ping til Norge).
2. Gå til **Compute -> Instances -> Create Instance**:
   - **Image:** Ubuntu 24.04 (eller 22.04) Minimal / Standard.
   - **Shape:** Ampere (ARM) -> `VM.Standard.A1.Flex` -> Sett **4 OCPU** og **24 GB RAM**.
   - **SSH Keys:** Last ned privatnøkkelen (`.key`) til Macen/PC-en din.
3. **Åpne porter i Oracle VCN (Security List):**
   - Gå til instansen din -> Klikk på **Subnet** -> **Default Security List** -> **Add Ingress Rules**:
     - **Regel 1 (Minecraft):** Source CIDR `0.0.0.0/0`, Protocol `TCP`, Destination Port Range `25565`
     - **Regel 2 (Voice Chat):** Source CIDR `0.0.0.0/0`, Protocol `UDP`, Destination Port Range `24454`
     - **Regel 3 (Nettside HTTP):** Source CIDR `0.0.0.0/0`, Protocol `TCP`, Destination Port Range `80`
     - **Regel 4 (Nettside HTTPS):** Source CIDR `0.0.0.0/0`, Protocol `TCP`, Destination Port Range `443`
4. **Koble domenet `mc.drita.no` (DNS):**
   - Opprett en **A-record** for `mc` på `drita.no` som peker på den offentlige IP-adressen til Oracle-instansen.
   - *(Bruker du Cloudflare DNS? Sett `mc.drita.no` til **DNS only** / grå sky – ellers blokkeres Minecraft-trafikken!)*
   - Da fungerer `mc.drita.no` både som serveradresse i Minecraft og som nettside på `https://mc.drita.no` (Caddy ordner HTTPS-sertifikat automatisk).

*(Tips: Hvis Oracle avviser bankkortet ved registrering, gå til [Hetzner Cloud](https://www.hetzner.com/cloud), velg plassering **Helsinki** eller **Falkenstein**, og velg **CAX21 (8 GB RAM, ~65 kr/mnd)** eller **CAX31 (16 GB RAM)** – resten av oppsettet under er 100% identisk!)*

### Steg 2: Kjør det automatiske oppsettsskriptet på serveren
Logg inn på serveren med SSH fra Macen eller PC-en din:
```bash
ssh -i ~/Downloads/ssh-key.key ubuntu@<SERVER-IP>
```

Klon GitHub-repoet ditt og kjør oppstartsskriptet:
```bash
git clone https://github.com/<DITT-GITHUB-BRUKERNAVN>/drita-jule-smp.git
cd drita-jule-smp/server
cp .env.example .env
nano .env   # Legg inn Minecraft-brukernavnet ditt i MC_OPS, og sjekk SITE_DOMAIN=mc.drita.no
chmod +x setup-oracle-server.sh
./setup-oracle-server.sh
```

### Steg 3: Forhåndsgenerer verdenen med Chunky (Anbefales!)
Når serveren har startet første gang (følg med via `sudo docker logs -f drita-jule-smp`), kjør disse to kommandoene for å generere en stor radius rundt spawn på forhånd, så dere aldri opplever lag når dere utforsker Tectonic-fjellene:
```bash
sudo docker exec drita-jule-smp rcon-cli chunky radius 4000
sudo docker exec drita-jule-smp rcon-cli chunky start
```

---

## 📦 Alle inkluderte Mods og Shaders (Minecraft 26.3 Fabric)

| Kategori | Inkluderte Mods (`26.3` Fabric) |
| :--- | :--- |
| **Vinter & Verden** | **Drita Jule Winter Mode** *(Snø i alle vanlige biomer, tørre ørkener/savanner)*, **Tectonic** *(Dramatiske fjell og elver)*, **Towns and Towers**, **Dungeons and Taverns** |
| **Juledekor & Kos** | **DecorationX: Christmas** *(235+ 3D-juleblokker, peiser, lenestoler, trær, gaver)*, **Macaw's Holidays**, **Macaw's Furniture**, **Farmer's Delight Refabricated**, **Storage Delight**, **Simple Hats** |
| **Mindre Grinding (QoL)** | **VeinMiner** *(Hold `§`/`~` for trær og malm)*, **Waystones**, **Traveler's Backpack**, **Universal Graves** *(Gravsteiner)*, **Lootr** *(Egen loot i kister)*, **Just Enough Items (JEI)**, **Jade**, **AppleSkin** |
| **Sosialt & Kart** | **Simple Voice Chat** *(Proximity Voice)*, **Xaero's Minimap**, **Xaero's World Map** |
| **Visuelt, Lyd & Shaders** | **Iris Shaders** + **Complementary Shaders - Reimagined**, **Distant Horizons** *(LOD)*, **Particle Rain** *(Snøflak i vinden)*, **LambDynamicLights**, **Presence Footsteps**, **AmbientSounds**, **Fresh Animations** |
| **Ytelse & Server** | **Sodium**, **Lithium**, **FerriteCore**, **ImmediatelyFast**, **Entity Culling**, **Chunky** *(Pre-generator)*, **Mod Menu** |

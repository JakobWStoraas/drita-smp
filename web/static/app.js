(() => {
  "use strict";

  const statusPill = document.getElementById("status-pill");
  const statusText = document.getElementById("status-text");
  const serverAddressEl = document.getElementById("server-address");
  const downloadBtn = document.getElementById("download-btn");
  const downloadBtnTitle = document.getElementById("download-btn-title");
  const downloadFilenameEl = document.getElementById("download-filename");
  const fallbackDownloadLink = document.getElementById("fallback-download-link");
  const step2Link = document.getElementById("step-2-link");
  const packMetaHintEl = document.getElementById("pack-meta-hint");
  const metaMc = document.getElementById("meta-mc");
  const metaFabric = document.getElementById("meta-fabric");
  const metaMods = document.getElementById("meta-mods");
  const metaVersion = document.getElementById("meta-version");
  const toastEl = document.getElementById("toast");
  const toastMsgEl = document.getElementById("toast-message");

  let currentServerAddress = serverAddressEl ? serverAddressEl.textContent.trim() : "mc.drita.no";
  let toastTimer = null;

  function showToast(message) {
    if (!toastEl || !toastMsgEl) return;
    toastMsgEl.textContent = message;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl.classList.remove("show");
    }, 2600);
  }

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }

  function setupCopyButtons() {
    document.querySelectorAll("[data-copy-ip]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await copyToClipboard(currentServerAddress);
          showToast(`Kopierte ${currentServerAddress} til utklippstavlen!`);
          btn.classList.add("copied");
          const label = btn.querySelector(".copy-label");
          if (label) {
            const original = label.innerHTML;
            label.textContent = "Kopiert! ✓";
            setTimeout(() => {
              label.innerHTML = original;
              btn.classList.remove("copied");
            }, 2000);
          }
        } catch {
          showToast(`Klarte ikke å kopiere automatisk – kopier ${currentServerAddress} manuelt.`);
        }
      });
    });
  }

  function updateServerAddress(addr) {
    if (!addr) return;
    currentServerAddress = addr;
    if (serverAddressEl) serverAddressEl.textContent = addr;
    document.querySelectorAll("[data-ip-display]").forEach((el) => {
      el.textContent = addr;
    });
  }

  function updateModpackUI(pack) {
    if (!pack) {
      if (packMetaHintEl) packMetaHintEl.textContent = "Ingen .mrpack funnet";
      return;
    }
    if (metaMc && pack.mcVersion) metaMc.textContent = pack.mcVersion;
    if (metaFabric && pack.fabricVersion) metaFabric.textContent = pack.fabricVersion;
    if (metaMods && pack.modCount) metaMods.textContent = String(pack.modCount);
    if (metaVersion && pack.version) metaVersion.textContent = `v${pack.version}`;

    if (packMetaHintEl) {
      packMetaHintEl.textContent = pack.modrinthUrl
        ? `v${pack.version} • 1-klikks Update på Modrinth`
        : `v${pack.version} • ${pack.sizeFormatted || "Klar"}`;
    }

    if (pack.modrinthUrl && downloadBtn) {
      downloadBtn.href = pack.modrinthUrl;
      downloadBtn.removeAttribute("download");
      downloadBtn.target = "_blank";
      downloadBtn.rel = "noopener noreferrer";
      if (downloadBtnTitle) downloadBtnTitle.textContent = "Installer via Modrinth (Auto-Update)";
      if (downloadFilenameEl) downloadFilenameEl.textContent = `Drita SMP v${pack.version} • 1-klikks oppdatering`;
      if (fallbackDownloadLink && pack.downloadUrl) {
        fallbackDownloadLink.href = pack.downloadUrl;
        fallbackDownloadLink.setAttribute("download", pack.filename || "Drita-SMP.mrpack");
        fallbackDownloadLink.hidden = false;
      }
      if (step2Link) {
        step2Link.href = pack.modrinthUrl;
        step2Link.removeAttribute("download");
        step2Link.target = "_blank";
        step2Link.rel = "noopener noreferrer";
      }
    } else if (downloadBtn && pack.downloadUrl) {
      downloadBtn.href = pack.downloadUrl;
      downloadBtn.setAttribute("download", pack.filename || "Drita-SMP.mrpack");
      if (downloadFilenameEl && pack.filename) {
        downloadFilenameEl.textContent = pack.sizeFormatted
          ? `${pack.filename} • ${pack.sizeFormatted}`
          : pack.filename;
      }
    }
  }

  function updateStatusUI(status) {
    if (!statusPill || !statusText) return;
    statusPill.classList.remove("status-loading", "status-online", "status-offline");

    if (status && status.online) {
      statusPill.classList.add("status-online");
      const online = Number(status.playersOnline ?? 0);
      const max = Number(status.playersMax ?? 12);
      const playerLabel = online === 1 ? "spiller" : "spillere";
      statusText.textContent = `Serveren er ONLINE • ${online} / ${max} ${playerLabel}`;
    } else {
      statusPill.classList.add("status-offline");
      statusText.textContent = "Serveren er OFFLINE akkurat nå";
    }
  }

  async function fetchInfo() {
    try {
      const resp = await fetch("/api/info", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      if (data.serverAddress) updateServerAddress(data.serverAddress);
      if (data.modpack) updateModpackUI(data.modpack);
      updateStatusUI(data.status);
    } catch {
      updateStatusUI({ online: false });
    }
  }

  // -------------------------------------------------------------------------
  // Subtile nordiske ildfluer i bakgrunnen med av/på-knapp
  // -------------------------------------------------------------------------
  function setupFireflies() {
    const canvas = document.getElementById("firefly-canvas");
    const toggleBtn = document.getElementById("ambient-toggle");
    const toggleLabel = toggleBtn ? toggleBtn.querySelector(".ambient-toggle-label") : null;
    if (!canvas) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const savedPref = localStorage.getItem("drita-fireflies");
    let enabled = savedPref !== null ? savedPref === "on" : !prefersReduced;
    let animId = null;
    let flies = [];

    function createFly() {
      const warm = Math.random() < 0.65;
      return {
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        r: 1.2 + Math.random() * 2.1,
        vx: (Math.random() - 0.5) * 0.28,
        vy: -0.08 - Math.random() * 0.22,
        phase: Math.random() * Math.PI * 2,
        pulseSpeed: 0.014 + Math.random() * 0.02,
        color: warm ? [245, 205, 115] : [80, 225, 175],
      };
    }

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(window.innerWidth * dpr);
      canvas.height = Math.floor(window.innerHeight * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const count = Math.min(48, Math.max(20, Math.floor(window.innerWidth / 34)));
      flies = Array.from({ length: count }, createFly);
    }

    function draw() {
      if (!enabled) return;
      ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

      for (const f of flies) {
        f.phase += f.pulseSpeed;
        f.x += f.vx + Math.sin(f.phase * 0.7) * 0.18;
        f.y += f.vy;

        if (f.y < -12) {
          f.y = window.innerHeight + 12;
          f.x = Math.random() * window.innerWidth;
        }
        if (f.x < -12) f.x = window.innerWidth + 12;
        if (f.x > window.innerWidth + 12) f.x = -12;

        const alpha = 0.14 + (Math.sin(f.phase) * 0.5 + 0.5) * 0.52;
        const [r, g, b] = f.color;

        const grad = ctx.createRadialGradient(f.x, f.y, 0, f.x, f.y, f.r * 4.5);
        grad.addColorStop(0, `rgba(${r}, ${g}, ${b}, ${alpha})`);
        grad.addColorStop(1, `rgba(${r}, ${g}, ${b}, 0)`);
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r * 4.5, 0, Math.PI * 2);
        ctx.fill();
      }

      animId = requestAnimationFrame(draw);
    }

    function applyState() {
      if (toggleBtn) toggleBtn.setAttribute("aria-pressed", String(enabled));
      if (toggleLabel) toggleLabel.textContent = enabled ? "Ildfluer: På" : "Ildfluer: Av";
      canvas.classList.toggle("ambient-hidden", !enabled);

      if (enabled) {
        if (!animId) animId = requestAnimationFrame(draw);
      } else if (animId) {
        cancelAnimationFrame(animId);
        animId = null;
        ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
      }
    }

    resize();
    window.addEventListener("resize", resize, { passive: true });

    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        enabled = !enabled;
        localStorage.setItem("drita-fireflies", enabled ? "on" : "off");
        applyState();
      });
    }

    applyState();
  }

  setupCopyButtons();
  setupFireflies();
  fetchInfo();
  setInterval(fetchInfo, 30000);
})();

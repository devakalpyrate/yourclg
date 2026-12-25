// Navigation and Back to Top
document.addEventListener("DOMContentLoaded", () => {
  const navbar = document.querySelector(".navbar");
  const navToggle = document.getElementById("navToggle");
  const mobileMenu = document.getElementById("mobileMenu");
  const closeMenu = document.getElementById("closeMenu");

  // Helper functions to open and close mobile drawer
  function openDrawer() {
    if (!mobileMenu) return;
    const currentPopover = document.getElementById("appsLauncherPopover");
    if (currentPopover && currentPopover.classList.contains("open")) {
      currentPopover.classList.remove("open");
      const currentBtn = document.getElementById("appsLauncherBtn");
      const currentMobileBtn = document.getElementById("mobileAppsLauncherBtn");
      if (currentBtn) currentBtn.classList.remove("active");
      if (currentMobileBtn) currentMobileBtn.classList.remove("active");
    }
    if (navbar && navbar.classList.contains("scrolled")) {
      mobileMenu.classList.add("is-scrolled");
    } else {
      mobileMenu.classList.remove("is-scrolled");
    }
    mobileMenu.classList.add("open");
    if (navToggle) navToggle.classList.add("active");
    document.body.style.overflow = "hidden";
    if (typeof updateStorageUI === "function") {
      updateStorageUI();
    }
  }

  function closeDrawer() {
    if (!mobileMenu) return;
    mobileMenu.classList.remove("open");
    if (navToggle) navToggle.classList.remove("active");
    document.body.style.overflow = "";
  }

  if (navToggle && mobileMenu) {
    navToggle.addEventListener("click", () => {
      if (mobileMenu.classList.contains("open")) {
        closeDrawer();
      } else {
        openDrawer();
      }
    });

    if (closeMenu) {
      closeMenu.addEventListener("click", closeDrawer);
    }

    // Close on clicking backdrop (outside .mobile-menu-panel)
    mobileMenu.addEventListener("click", (e) => {
      if (e.target === mobileMenu) {
        closeDrawer();
      }
    });

    // Close when clicking any menu link inside drawer
    const menuLinks = mobileMenu.querySelectorAll("a");
    menuLinks.forEach((link) => {
      link.addEventListener("click", () => {
        closeDrawer();
      });
    });

    // Close on Escape key
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && mobileMenu.classList.contains("open")) {
        closeDrawer();
      }
    });
  }

  // Scroll state for navbar (.scrolled) and back-to-top button
  const btt = document.getElementById("backToTop");
  let isTicking = false;

  function handleScroll() {
    const scrollY = window.scrollY;

    // Dynamic scrolled navbar styling
    if (navbar) {
      if (scrollY > 20) {
        navbar.classList.add("scrolled");
      } else {
        navbar.classList.remove("scrolled");
      }
    }

    // Back to top button visibility
    if (btt) {
      btt.classList.toggle("visible", scrollY > 400);
    }

    isTicking = false;
  }

  window.addEventListener(
    "scroll",
    () => {
      if (!isTicking) {
        window.requestAnimationFrame(handleScroll);
        isTicking = true;
      }
    },
    { passive: true },
  );

  // Initial check on load in case page is refreshed while scrolled
  handleScroll();

  if (btt) {
    btt.addEventListener("click", () => {
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  }

  // ══════════════════════════════════════════════════════════════════════
  // BROWSER STORAGE PROFILE INDICATOR (Desktop Navbar & Mobile Drawer)
  // ══════════════════════════════════════════════════════════════════════

  function getStorageStats() {
    let totalChars = 0;
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key) {
          const val = localStorage.getItem(key) || "";
          totalChars += key.length + val.length;
        }
      }
    } catch (e) {}

    const totalBytes = totalChars * 2; // UTF-16 chars = ~2 bytes
    const maxBytes = 5 * 1024 * 1024; // 5 MB standard allocation
    const freeBytes = Math.max(0, maxBytes - totalBytes);

    const usedMB = (totalBytes / (1024 * 1024)).toFixed(2);
    const freeMB = (freeBytes / (1024 * 1024)).toFixed(2);
    const freePercent = ((freeBytes / maxBytes) * 100).toFixed(1);
    const usedPercent = (100 - parseFloat(freePercent)).toFixed(1);

    return {
      totalMB: "5.00 MB",
      usedMB,
      freeMB,
      freePercent,
      usedPercent,
      totalBytes,
    };
  }

  function updateStorageUI() {
    const stats = getStorageStats();

    // 1. Update Desktop Popover
    const popoverFreeVal = document.getElementById("popoverFreeVal");
    const popoverUsedVal = document.getElementById("popoverUsedVal");
    const popoverProgressFill = document.getElementById("popoverProgressFill");
    const desktopStorageDot = document.getElementById("desktopStorageDot");

    if (popoverFreeVal) {
      popoverFreeVal.innerText = `${stats.freeMB} MB (${stats.freePercent}% Baaki)`;
    }
    if (popoverUsedVal) {
      popoverUsedVal.innerText = `${stats.usedMB} MB / 5.00 MB`;
    }
    if (popoverProgressFill) {
      popoverProgressFill.style.width = `${stats.freePercent}%`;
      if (parseFloat(stats.freePercent) < 15) {
        popoverProgressFill.style.background = "#ef4444";
        if (desktopStorageDot) desktopStorageDot.style.background = "#ef4444";
      } else if (parseFloat(stats.freePercent) < 40) {
        popoverProgressFill.style.background = "#eab308";
        if (desktopStorageDot) desktopStorageDot.style.background = "#eab308";
      } else {
        popoverProgressFill.style.background =
          "linear-gradient(90deg, #22c55e, #38bdf8)";
        if (desktopStorageDot) desktopStorageDot.style.background = "#22c55e";
      }
    }

    // 2. Update Mobile Drawer Widget
    const mobileFreeVal = document.getElementById("mobileFreeVal");
    const mobileFreeBadge = document.getElementById("mobileFreeBadge");
    const mobileProgressFill = document.getElementById("mobileProgressFill");

    if (mobileFreeVal) {
      mobileFreeVal.innerText = `${stats.freeMB} MB Baaki`;
    }
    if (mobileFreeBadge) {
      mobileFreeBadge.innerText = `${stats.freePercent}% Free`;
    }
    if (mobileProgressFill) {
      mobileProgressFill.style.width = `${stats.freePercent}%`;
      if (parseFloat(stats.freePercent) < 15) {
        mobileProgressFill.style.background = "#ef4444";
      } else if (parseFloat(stats.freePercent) < 40) {
        mobileProgressFill.style.background = "#eab308";
      } else {
        mobileProgressFill.style.background =
          "linear-gradient(90deg, #22c55e, #38bdf8)";
      }
    }

    // 3. Update Apps Launcher Bottom Bar (Zero text, only the bar)
    const appsStorageFill = document.getElementById("appsStorageFill");
    const appsStorageTrack = document.getElementById("appsStorageTrack");
    if (appsStorageFill) {
      appsStorageFill.style.width = `${stats.freePercent}%`;
      if (parseFloat(stats.freePercent) < 15) {
        appsStorageFill.style.background = "#ef4444";
      } else if (parseFloat(stats.freePercent) < 40) {
        appsStorageFill.style.background = "#eab308";
      } else {
        appsStorageFill.style.background =
          "linear-gradient(90deg, #22c55e, #38bdf8)";
      }
    }
    if (appsStorageTrack) {
      appsStorageTrack.title = `Browser Storage: ${stats.freeMB} Free (${stats.freePercent}%)`;
    }
  }

  function initStorageWidgets() {
    updateStorageUI();
  }

  // ══════════════════════════════════════════════════════════════════════
  // GOOGLE & ZOHO STYLE 3x3 APPS LAUNCHER MATRIX (16x16)
  // ══════════════════════════════════════════════════════════════════════

  function initAppsLauncher() {
    // Ensure shared SVG gradients are defined globally in body (never display:none, zero duplicate IDs)
    if (!document.getElementById("neonGradientNav")) {
      const globalDefs = document.createElement("div");
      globalDefs.innerHTML = `
                <svg width="0" height="0" style="position:absolute;width:0;height:0;overflow:hidden;pointer-events:none;" aria-hidden="true">
                    <defs>
                        <linearGradient id="neonGradientNav" x1="120" y1="30" x2="955" y2="520" gradientUnits="userSpaceOnUse">
                            <stop offset="0%" stop-color="#00f2fe" />
                            <stop offset="35%" stop-color="#2563eb" />
                            <stop offset="72%" stop-color="#d946ef" />
                            <stop offset="100%" stop-color="#ec4899" />
                        </linearGradient>
                        <linearGradient id="coreGradientNav" x1="120" y1="30" x2="955" y2="520" gradientUnits="userSpaceOnUse">
                            <stop offset="0%" stop-color="#ffffff" />
                            <stop offset="50%" stop-color="#d8e2ff" />
                            <stop offset="100%" stop-color="#ffd6f9" />
                        </linearGradient>
                    </defs>
                </svg>
            `.trim();
      if (globalDefs.firstElementChild) {
        document.body.insertBefore(
          globalDefs.firstElementChild,
          document.body.firstChild,
        );
      }
    }

    const lowerPath = window.location.pathname.toLowerCase();
    const inSubdir =
      lowerPath.includes("1styearsub") || lowerPath.includes("2ndyearsub");
    const prefix = inSubdir ? "../" : "";

    const appsLauncherIconHTML = `
            <span class="apps-icon-stack">
                <svg class="apps-matrix-icon" width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                    <circle cx="2.5" cy="2.5" r="1.6"></circle>
                    <circle cx="8" cy="2.5" r="1.6"></circle>
                    <circle cx="13.5" cy="2.5" r="1.6"></circle>
                    <circle cx="2.5" cy="8" r="1.6"></circle>
                    <circle cx="8" cy="8" r="1.6"></circle>
                    <circle cx="13.5" cy="8" r="1.6"></circle>
                    <circle cx="2.5" cy="13.5" r="1.6"></circle>
                    <circle cx="8" cy="13.5" r="1.6"></circle>
                    <circle cx="13.5" cy="13.5" r="1.6"></circle>
                </svg>
                <svg class="apps-neon-icon" width="16" height="16" viewBox="7 -35 1060 1060" fill="none" aria-hidden="true">
                    <path d="M 124 35 L 124 195 C 124 275, 165 305, 255 335 C 420 390, 560 442, 692 484 C 560 526, 420 582, 255 645 C 165 680, 124 715, 122 800 L 122 955 C 330 890, 535 765, 622 685 C 785 595, 895 520, 916 499 L 952 484 L 916 469 C 895 440, 785 350, 622 252 C 535 190, 330 95, 124 35 Z" stroke="url(#neonGradientNav)" stroke-width="70" stroke-opacity="0.25" stroke-linejoin="round" />
                    <path class="neon-laser-path" pathLength="1000" d="M 124 35 L 124 195 C 124 275, 165 305, 255 335 C 420 390, 560 442, 692 484 C 560 526, 420 582, 255 645 C 165 680, 124 715, 122 800 L 122 955 C 330 890, 535 765, 622 685 C 785 595, 895 520, 916 499 L 952 484 L 916 469 C 895 440, 785 350, 622 252 C 535 190, 330 95, 124 35 Z" stroke="url(#neonGradientNav)" stroke-width="120" stroke-linecap="round" stroke-linejoin="round" />
                    <path class="neon-core-path" pathLength="1000" d="M 124 35 L 124 195 C 124 275, 165 305, 255 335 C 420 390, 560 442, 692 484 C 560 526, 420 582, 255 645 C 165 680, 124 715, 122 800 L 122 955 C 330 890, 535 765, 622 685 C 785 595, 895 520, 916 499 L 952 484 L 916 469 C 895 440, 785 350, 622 252 C 535 190, 330 95, 124 35 Z" stroke="url(#coreGradientNav)" stroke-width="50" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
            </span>
        `;
    const matrixSVG = appsLauncherIconHTML;

    const appsPopoverHTML = `
            <div class="alp-header">
                <span class="alp-header-title">Apps</span>
            </div>
            <div class="alp-grid">
                <a href="https://angkor-ai.vercel.app/" target="_blank" rel="noopener noreferrer" class="alp-item" title="Angkor AI">
                    <div class="alp-item-icon">
                        <img src="${prefix}images/angkor.png" alt="Angkor AI" onerror="this.onerror=null;this.src='https://angkor-ai.vercel.app/favicon.ico';" />
                    </div>
                    <span class="alp-item-name">Angkor AI</span>
                </a>
                <a href="https://meta-cleaner-dlm.vercel.app/" target="_blank" rel="noopener noreferrer" class="alp-item" title="MetaCleaner">
                    <div class="alp-item-icon">
                        <img src="${prefix}images/metacleaner.png" alt="MetaCleaner" onerror="this.onerror=null;this.src='https://meta-cleaner-dlm.vercel.app/favicon.ico';" />
                    </div>
                    <span class="alp-item-name">MetaCleaner</span>
                </a>
                <a href="https://app-nine-mu-47.vercel.app/" target="_blank" rel="noopener noreferrer" class="alp-item" title="DukaanAI — Voice Operating System for Retail">
                    <div class="alp-item-icon">
                        <img src="${prefix}images/dukaan.png" alt="Dukaan AI" onerror="this.onerror=null;this.src='https://app-nine-mu-47.vercel.app/favicon.ico';" />
                    </div>
                    <span class="alp-item-name">Dukaan AI</span>
                </a>
            </div>
            <div class="alp-storage-track" id="appsStorageTrack" title="Browser Storage">
                <div class="alp-storage-fill" id="appsStorageFill" style="width: 100%;"></div>
            </div>
        `;

    // 1. Desktop Navbar Wrapper
    const navbarLinks = document.querySelector(".navbar-links");
    let wrapper = document.getElementById("appsLauncherWrapper");

    if (navbarLinks && !wrapper) {
      const oldAppsLink = navbarLinks.querySelector('a[href*="apps.html"]');

      wrapper = document.createElement("div");
      wrapper.className = "apps-launcher-wrapper";
      wrapper.id = "appsLauncherWrapper";
      wrapper.innerHTML = `
                <button class="apps-launcher-btn" id="appsLauncherBtn" type="button" title="Apps" aria-label="Apps" aria-expanded="false">
                    ${matrixSVG}
                </button>
                <div class="apps-launcher-popover" id="appsLauncherPopover" role="dialog" aria-label="DLM Apps Launcher">
                    ${appsPopoverHTML}
                </div>
            `;

      if (oldAppsLink) {
        oldAppsLink.replaceWith(wrapper);
      } else {
        navbarLinks.appendChild(wrapper);
      }
    }

    // Get popover reference (it may be in wrapper or in body)
    let popover = document.getElementById("appsLauncherPopover");
    if (!popover && wrapper) {
      popover = wrapper.querySelector("#appsLauncherPopover");
    }
    if (!popover) {
      popover = document.createElement("div");
      popover.className = "apps-launcher-popover";
      popover.id = "appsLauncherPopover";
      popover.setAttribute("role", "dialog");
      popover.setAttribute("aria-label", "DLM Apps Launcher");
      popover.innerHTML = appsPopoverHTML;
      if (wrapper) {
        wrapper.appendChild(popover);
      } else {
        document.body.appendChild(popover);
      }
    }

    const btn = document.getElementById("appsLauncherBtn");

    // 2. Ensure popover is placed in document.body when on mobile (<= 900px)
    // This is critical because on mobile .navbar-links has display: none, which hides all children!
    function syncPopoverLocation() {
      const currentPopover = document.getElementById("appsLauncherPopover");
      const currentWrapper = document.getElementById("appsLauncherWrapper");
      if (!currentPopover) return;

      if (window.innerWidth <= 900) {
        if (currentPopover.parentElement !== document.body) {
          document.body.appendChild(currentPopover);
        }
      } else {
        if (currentWrapper && currentPopover.parentElement !== currentWrapper) {
          currentWrapper.appendChild(currentPopover);
        }
      }
    }

    syncPopoverLocation();
    window.addEventListener("resize", syncPopoverLocation);

    function toggleLauncher(e) {
      if (e) {
        e.preventDefault();
        e.stopPropagation();
      }
      const currentPopover = document.getElementById("appsLauncherPopover");
      if (!currentPopover) return;

      // Ensure popover is in body if on mobile
      if (
        window.innerWidth <= 900 &&
        currentPopover.parentElement !== document.body
      ) {
        document.body.appendChild(currentPopover);
      }

      const isOpen = currentPopover.classList.toggle("open");
      const currentBtn = document.getElementById("appsLauncherBtn");
      const currentMobileBtn = document.getElementById("mobileAppsLauncherBtn");

      if (currentBtn) {
        currentBtn.classList.toggle("active", isOpen);
        currentBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
      }
      if (currentMobileBtn) {
        currentMobileBtn.classList.toggle("active", isOpen);
        currentMobileBtn.setAttribute(
          "aria-expanded",
          isOpen ? "true" : "false",
        );
        if (!isOpen) currentMobileBtn.blur();
      }

      // Close storage profile popover if open
      const storagePopover = document.getElementById("storageProfilePopover");
      const storageBtn = document.getElementById("storageProfileBtn");
      if (isOpen && storagePopover) {
        storagePopover.classList.remove("open");
        if (storageBtn) storageBtn.classList.remove("active");
      }
    }

    function closeLauncher() {
      const currentPopover = document.getElementById("appsLauncherPopover");
      if (currentPopover && currentPopover.classList.contains("open")) {
        currentPopover.classList.remove("open");
        const currentBtn = document.getElementById("appsLauncherBtn");
        const currentMobileBtn = document.getElementById(
          "mobileAppsLauncherBtn",
        );
        if (currentBtn) {
          currentBtn.classList.remove("active");
          currentBtn.setAttribute("aria-expanded", "false");
        }
        if (currentMobileBtn) {
          currentMobileBtn.classList.remove("active");
          currentMobileBtn.setAttribute("aria-expanded", "false");
          currentMobileBtn.blur();
        }
      }
    }

    if (btn) {
      btn.addEventListener("click", toggleLauncher);
    }

    // Close when clicking outside
    document.addEventListener("click", (e) => {
      const currentPopover = document.getElementById("appsLauncherPopover");
      const currentWrapper = document.getElementById("appsLauncherWrapper");
      const currentMobileBtn = document.getElementById("mobileAppsLauncherBtn");

      if (
        (currentWrapper && currentWrapper.contains(e.target)) ||
        (currentPopover && currentPopover.contains(e.target)) ||
        (currentMobileBtn && currentMobileBtn.contains(e.target))
      ) {
        return;
      }
      closeLauncher();
    });

    // Close on Escape key
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeLauncher();
      }
    });

    // Prevent click events inside popover from bubbling up and closing it
    if (popover) {
      popover.addEventListener("click", (e) => {
        e.stopPropagation();
      });

      // Close launcher when an app link item is clicked
      popover.querySelectorAll(".alp-item").forEach((item) => {
        item.addEventListener("click", () => {
          closeLauncher();
        });
      });
    }

    // 3. Mobile Navbar Trigger Button on Left Side (smaller 3x3 matrix)
    const navbarBrand = document.querySelector(".navbar-brand");
    let mobileBtn = document.getElementById("mobileAppsLauncherBtn");
    if (navbarBrand && !mobileBtn) {
      mobileBtn = document.createElement("button");
      mobileBtn.className = "apps-launcher-btn mobile-apps-btn";
      mobileBtn.id = "mobileAppsLauncherBtn";
      mobileBtn.type = "button";
      mobileBtn.title = "Apps";
      mobileBtn.setAttribute("aria-label", "Apps");
      mobileBtn.innerHTML = matrixSVG;

      navbarBrand.insertBefore(mobileBtn, navbarBrand.firstChild);
    }

    if (mobileBtn) {
      mobileBtn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        toggleLauncher(e);
        if (mobileMenu && mobileMenu.classList.contains("open")) {
          closeDrawer();
        }
      });
    }
  }

  initAppsLauncher();
  initStorageWidgets();

  // Sync storage if highlights are updated in another tab or viewer
  window.addEventListener("storage", () => {
    updateStorageUI();
  });

  // Track internal link navigation so intro isn't triggered when switching pages (About -> Home, etc.)
  document.addEventListener(
    "click",
    (e) => {
      const link = e.target.closest("a");
      if (!link) return;
      const href = link.getAttribute("href");
      if (!href || href.startsWith("#") || href.startsWith("javascript:"))
        return;
      if (
        !href.startsWith("http://") &&
        !href.startsWith("https://") &&
        !href.startsWith("mailto:") &&
        !href.startsWith("tel:")
      ) {
        try {
          sessionStorage.setItem("btxLastInternalNav", Date.now().toString());
        } catch (err) {}
      } else if (
        href.includes(window.location.hostname) ||
        href.includes("btechx")
      ) {
        try {
          sessionStorage.setItem("btxLastInternalNav", Date.now().toString());
        } catch (err) {}
      }
    },
    { capture: true, passive: true },
  );
});

function getBTechXActiveUid() {
  try {
    const token = localStorage.getItem("btechx_access_token");
    const raw = localStorage.getItem("btechx_user");
    if (token && raw) {
      const u = JSON.parse(raw);
      return u && u.id ? String(u.id) : "";
    }
  } catch (e) {}
  return "";
}

// Persistent Browser JSON Theme Database (IndexedDB + CacheStorage JSON + localStorage + Server Sync)
window.BTechXThemeStore = (function () {
  const DB_NAME = "btechx_theme_db";
  const STORE_NAME = "prefs";
  const RECORD_KEY = "btechx_theme.json";
  const CACHE_NAME = "btechx-theme-store-v1";
  const CACHE_URL = "/__btechx_theme.json";
  const LS_JSON_KEY = "btechx_theme_json";

  function readLocalJson() {
    try {
      const raw = localStorage.getItem(LS_JSON_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch (e) {}
    return null;
  }

  function applyClasses(rec) {
    if (!rec || typeof rec !== "object") return;
    if (typeof rec.light_theme === "boolean") {
      document.documentElement.classList.toggle("btechx-light-theme", rec.light_theme);
    }
    if (typeof rec.minimal_mode === "boolean") {
      document.documentElement.classList.toggle("btechx-minimal", rec.minimal_mode);
    }
    try {
      window.dispatchEvent(new CustomEvent("btechx:theme-changed", { detail: rec }));
    } catch (e) {}
  }

  let themeChannel = null;
  if (typeof BroadcastChannel === "function") {
    try {
      themeChannel = new BroadcastChannel("btechx_theme_sync");
      themeChannel.addEventListener("message", (ev) => {
        if (ev && ev.data && typeof ev.data === "object") {
          writeLocalMirror(ev.data);
          applyClasses(ev.data);
        }
      });
    } catch (e) {}
  }

  window.addEventListener("storage", (e) => {
    if (!e || !e.key) return;
    if (
      e.key === LS_JSON_KEY ||
      e.key.startsWith("btechx_light_theme_") ||
      e.key.startsWith("btechx_minimal_mode_")
    ) {
      restoreSync();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) restoreSync();
  });

  function writeLocalMirror(rec) {
    try {
      localStorage.setItem(LS_JSON_KEY, JSON.stringify(rec));
      const uid = rec.uid || getBTechXActiveUid();
      if (uid && typeof rec.light_theme === "boolean") {
        localStorage.setItem(`btechx_light_theme_${uid}`, rec.light_theme ? "1" : "0");
      }
      if (uid && typeof rec.minimal_mode === "boolean") {
        localStorage.setItem(`btechx_minimal_mode_${uid}`, rec.minimal_mode ? "1" : "0");
      }
    } catch (e) {}
  }

  function writeIndexedDb(rec) {
    try {
      if (!("indexedDB" in window)) return;
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME);
        }
      };
      req.onsuccess = () => {
        try {
          const db = req.result;
          const tx = db.transaction(STORE_NAME, "readwrite");
          tx.objectStore(STORE_NAME).put(rec, RECORD_KEY);
          tx.oncomplete = () => db.close();
        } catch (e) {}
      };
    } catch (e) {}
  }

  function writeCacheJson(rec) {
    try {
      if (!("caches" in window)) return;
      caches.open(CACHE_NAME).then((cache) => {
        const resp = new Response(JSON.stringify(rec, null, 2), {
          headers: { "Content-Type": "application/json" },
        });
        return cache.put(CACHE_URL, resp);
      }).catch(() => {});
    } catch (e) {}
  }

  function readIndexedDb() {
    return new Promise((resolve) => {
      try {
        if (!("indexedDB" in window)) return resolve(null);
        const req = indexedDB.open(DB_NAME, 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains(STORE_NAME)) {
            db.createObjectStore(STORE_NAME);
          }
        };
        req.onsuccess = () => {
          try {
            const db = req.result;
            const tx = db.transaction(STORE_NAME, "readonly");
            const getReq = tx.objectStore(STORE_NAME).get(RECORD_KEY);
            getReq.onsuccess = () => {
              resolve(getReq.result && typeof getReq.result === "object" ? getReq.result : null);
            };
            getReq.onerror = () => resolve(null);
            tx.oncomplete = () => db.close();
          } catch (e) {
            resolve(null);
          }
        };
        req.onerror = () => resolve(null);
      } catch (e) {
        resolve(null);
      }
    });
  }

  function readCacheJson() {
    try {
      if (!("caches" in window)) return Promise.resolve(null);
      return caches.open(CACHE_NAME)
        .then((c) => c.match(CACHE_URL))
        .then((r) => (r ? r.json() : null))
        .catch(() => null);
    } catch (e) {
      return Promise.resolve(null);
    }
  }

  function save(partial, uidOverride) {
    const uid = uidOverride || getBTechXActiveUid() || "guest";
    const prev = readLocalJson() || {};
    const nextLight = typeof partial.light_theme === "boolean"
      ? partial.light_theme
      : Boolean(prev.light_theme);
    const nextMinimal = typeof partial.minimal_mode === "boolean"
      ? partial.minimal_mode
      : Boolean(prev.minimal_mode);
    const rec = {
      uid: String(uid),
      theme: nextLight ? "light" : "dark",
      light_theme: nextLight,
      minimal_mode: nextMinimal,
      updated_at: Number(partial.updated_at || Date.now()),
    };
    writeLocalMirror(rec);
    applyClasses(rec);
    if (themeChannel) {
      try { themeChannel.postMessage(rec); } catch (e) {}
    }
    writeIndexedDb(rec);
    writeCacheJson(rec);
    return rec;
  }

  function restoreSync() {
    const uid = getBTechXActiveUid();
    const rec = readLocalJson();
    let light = false;
    let minimal = false;
    if (uid && localStorage.getItem(`btechx_light_theme_${uid}`) !== null) {
      light = localStorage.getItem(`btechx_light_theme_${uid}`) === "1";
    } else if (rec && typeof rec.light_theme === "boolean") {
      light = rec.light_theme;
    }
    if (uid && localStorage.getItem(`btechx_minimal_mode_${uid}`) !== null) {
      minimal = localStorage.getItem(`btechx_minimal_mode_${uid}`) === "1";
    } else if (rec && typeof rec.minimal_mode === "boolean") {
      minimal = rec.minimal_mode;
    }
    applyClasses({ light_theme: light, minimal_mode: minimal });
  }

  function restoreAsync() {
    Promise.all([readIndexedDb(), readCacheJson()]).then(([idbRec, cacheRec]) => {
      const localRec = readLocalJson();
      const candidates = [localRec, idbRec, cacheRec].filter((r) => r && typeof r === "object" && typeof r.light_theme === "boolean");
      if (!candidates.length) return;
      candidates.sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0));
      const best = candidates[0];
      if (!localRec || Number(best.updated_at || 0) >= Number(localRec.updated_at || 0)) {
        writeLocalMirror(best);
        applyClasses(best);
      }
    }).catch(() => {});
  }

  return { save, restoreSync, restoreAsync, readLocalJson };
})();

// Apply Minimal Distraction-Free Mode & Invert Light Theme globally (strictly synced with Browser JSON DB)
(function applyGlobalUiPrefs() {
  try {
    if (window.BTechXThemeStore) {
      window.BTechXThemeStore.restoreSync();
      window.BTechXThemeStore.restoreAsync();
    }
    if (!window.__btechxScrollbarInit && !document.querySelector('script[src*="scrollbar.js"]')) {
      const isSub =
        window.location.pathname.includes("/1stYearSub/") ||
        window.location.pathname.includes("/2ndYearSub/");
      const s = document.createElement("script");
      s.src = (isSub ? "../assets/js/scrollbar.js?v=21.0" : "assets/js/scrollbar.js?v=21.0");
      document.head.appendChild(s);
    }
  } catch (e) {}
})();

// Clear any legacy persistent page zoom so native browser zoom works cleanly
(function clearLegacyPageZoom() {
  try {
    localStorage.removeItem("btechx_page_zoom");
    if (document.documentElement && document.documentElement.style.zoom) {
      document.documentElement.style.zoom = "";
    }
  } catch (e) {}
})();

(function hardenExternalLinks() {
  function applyRelTokens(link) {
    if (!link || link.getAttribute("target") !== "_blank") return;
    const existing = (link.getAttribute("rel") || "")
      .split(/\s+/)
      .filter(Boolean);
    if (!existing.includes("noopener")) existing.push("noopener");
    if (!existing.includes("noreferrer")) existing.push("noreferrer");
    link.setAttribute("rel", existing.join(" "));
  }

  function scanLinks() {
    document.querySelectorAll('a[target="_blank"]').forEach(applyRelTokens);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", scanLinks);
  } else {
    scanLinks();
  }

  document.addEventListener(
    "click",
    (e) => {
      const link =
        e.target && e.target.closest
          ? e.target.closest('a[target="_blank"]')
          : null;
      if (link) applyRelTokens(link);
    },
    true,
  );
})();

(function enforceProtectedAccess() {
  function isAuthenticated() {
    try {
      return Boolean(
        localStorage.getItem("btechx_access_token") &&
          localStorage.getItem("btechx_user"),
      );
    } catch (e) {
      return false;
    }
  }

  function isProtectedPath(path) {
    const clean = String(path || "").split("?")[0].split("#")[0].toLowerCase();
    return (
      clean.endsWith("paper.html") ||
      clean.endsWith("articles.html") ||
      clean.endsWith("xchat.html") ||
      clean.endsWith("video-viewer.html") ||
      clean.endsWith("settings.html") ||
      clean.endsWith("profile.html")
    );
  }

  const isSub =
    window.location.pathname.includes("/1stYearSub/") ||
    window.location.pathname.includes("/2ndYearSub/");
  const loginBase = isSub ? "../login.html" : "login.html";
  const welcomeBase = isSub ? "../welcome.html" : "welcome.html";
  const lowerPath = window.location.pathname.toLowerCase();

  if (
    !isAuthenticated() &&
    localStorage.getItem("btechx_guest") !== "1" &&
    localStorage.getItem("btechx_onboarded") !== "1" &&
    lowerPath !== "/" &&
    !lowerPath.endsWith("index.html") &&
    !lowerPath.endsWith("welcome.html") &&
    !lowerPath.endsWith("login.html") &&
    !lowerPath.endsWith("terms.html") &&
    !lowerPath.endsWith("privacy.html")
  ) {
    window.location.replace(welcomeBase);
    return;
  }

  if (isProtectedPath(window.location.pathname) && !isAuthenticated()) {
    const currentFile =
      window.location.pathname.split("/").pop() + window.location.search;
    window.location.replace(
      `${loginBase}?next=${encodeURIComponent(currentFile || "index.html")}`,
    );
    return;
  }

  document.addEventListener(
    "click",
    (e) => {
      if (isAuthenticated()) return;
      const link =
        e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (!link) return;
      const href = link.getAttribute("href") || "";
      if (isProtectedPath(href)) {
        e.preventDefault();
        const target = href.replace(/^\.\.\//, "");
        window.location.href = `${loginBase}?next=${encodeURIComponent(target)}`;
      }
    },
    true,
  );
})();

(function injectAuthNavLink() {
  function getAuthUser() {
    try {
      const rawUser = localStorage.getItem("btechx_user");
      if (rawUser && localStorage.getItem("btechx_guest") !== "1") {
        return JSON.parse(rawUser);
      }
    } catch (e) {}
    return null;
  }

  function hideProtectedLinksIfGuest(isLoggedIn) {
    document.documentElement.classList.toggle("btechx-authed", Boolean(isLoggedIn));
    if (isLoggedIn) return;
    document
      .querySelectorAll('a[href*="paper.html"], a[href*="articles.html"], a[href*="xchat.html"]')
      .forEach((el) => {
        const li = el.closest("li");
        if (li) {
          li.remove();
        } else {
          el.remove();
        }
      });
  }

  function ensureFootprintDefs() {
    if (document.getElementById("btechxFootprintDefs")) return;
    const defsSvg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    defsSvg.id = "btechxFootprintDefs";
    defsSvg.setAttribute("width", "0");
    defsSvg.setAttribute("height", "0");
    defsSvg.setAttribute("aria-hidden", "true");
    defsSvg.style.cssText =
      "position: absolute; width: 0; height: 0; overflow: hidden; pointer-events: none;";
    defsSvg.innerHTML = `
      <defs>
        <filter id="paint-texture" x="-15%" y="-15%" width="130%" height="130%">
          <feTurbulence type="fractalNoise" baseFrequency="0.065" numOctaves="4" result="noise" />
          <feDisplacementMap in="SourceGraphic" in2="noise" scale="4.2" xChannelSelector="R" yChannelSelector="G" result="displaced" />
          <feMerge>
            <feMergeNode in="displaced" />
          </feMerge>
        </filter>
        <g id="foot-paint-shape" class="paint-base" fill="#ffffff" style="fill: #ffffff;">
          <ellipse cx="32" cy="26" rx="13" ry="16" transform="rotate(-6 32 26)" />
          <ellipse cx="56" cy="22" rx="7.5" ry="10.5" transform="rotate(2 56 22)" />
          <ellipse cx="74" cy="28" rx="6.5" ry="9" transform="rotate(8 74 28)" />
          <ellipse cx="88" cy="40" rx="5.5" ry="7.8" transform="rotate(14 88 40)" />
          <ellipse cx="97" cy="56" rx="4.8" ry="6.8" transform="rotate(20 97 56)" />
          <path d="M 34,48 C 54,44 88,54 91,82 C 93,104 75,120 67,138 C 60,154 66,178 64,193 C 62,211 38,214 34,196 C 30,178 36,160 35,142 C 34,120 18,104 17,80 C 16,60 22,50 34,48 Z" />
          <circle cx="14" cy="44" r="1.8" opacity="0.7" />
          <circle cx="99" cy="74" r="2.2" opacity="0.65" />
          <circle cx="26" cy="186" r="1.6" opacity="0.6" />
          <circle cx="71" cy="166" r="1.5" opacity="0.55" />
          <circle cx="48" cy="41" r="1.4" opacity="0.75" />
        </g>
        <path id="spiral" d="M 0,0 C 1,-1 2.5,-0.5 2.5,1 C 2.5,3 0,4 -2,3 C -4,2 -4.5,-1 -3,-3 C -1.5,-5 2.5,-5.5 4.5,-3.5 C 6.5,-1.5 6,3 3.5,5" class="art-stroke" stroke-width="1.2" />
        <g id="kalash">
          <path d="M 0,-7 C -2,-11 -5,-12 -7,-10 C -5,-8 -3,-6 0,-5 Z" class="art-stroke" stroke-width="1.2"/>
          <path d="M 0,-7 C 2,-11 5,-12 7,-10 C 5,-8 3,-6 0,-5 Z" class="art-stroke" stroke-width="1.2"/>
          <ellipse cx="0" cy="-9" rx="2.5" ry="3.5" class="art-stroke" stroke-width="1.2"/>
          <path d="M -4,-5 L 4,-5 L 3,-2 C 8,0 8,6 4,9 L -4,9 C -8,6 -8,0 -3,-2 Z" class="art-stroke" stroke-width="1.3"/>
          <line x1="-5" y1="10" x2="5" y2="10" class="art-stroke" stroke-width="1.4"/>
        </g>
      </defs>
    `;
    document.body.appendChild(defsSvg);
  }

  function createFlipAvatarHTML(initial) {
    return `
      <span class="avatar-flip-scene" aria-hidden="true">
        <span class="avatar-flip-card">
          <span class="avatar-flip-face avatar-flip-front">${initial}</span>
          <span class="avatar-flip-face avatar-flip-back">
            <span class="padchinha-mini">
              <svg class="footprint-svg" viewBox="0 0 120 220" xmlns="http://www.w3.org/2000/svg">
                <g transform="translate(120, 0) scale(-1, 1)"><use href="#foot-paint-shape" /></g>
                <use href="#spiral" transform="translate(88, 26) scale(1.1)" />
                <use href="#spiral" transform="translate(64, 22) scale(0.75)" />
                <use href="#spiral" transform="translate(46, 28) scale(0.65)" />
                <use href="#spiral" transform="translate(32, 40) scale(0.55)" />
                <use href="#spiral" transform="translate(23, 56) scale(0.45)" />
                <path d="M 38,68 C 46,70 53,64 55,56 C 57,67 48,77 38,68 Z" class="art-stroke" stroke-width="1.4" />
                <use href="#spiral" transform="translate(78, 72) scale(1.7)" />
                <g transform="translate(48, 102) rotate(-32)">
                  <path d="M -13,0 C -8,-8 8,-8 13,0" class="art-stroke" stroke-width="1.6"/>
                  <line x1="-13" y1="0" x2="13" y2="0" class="art-stroke" stroke-width="1.1"/>
                  <line x1="0" y1="7" x2="0" y2="-13" class="art-stroke" stroke-width="1.3"/>
                  <polygon points="0,-16 -2.5,-11 2.5,-11" class="art-fill"/>
                </g>
                <use href="#kalash" transform="translate(76, 108) scale(0.95)" />
                <path d="M 55,130 L 57,144 C 58,148 64,148 64,143 L 62,130" class="art-stroke" stroke-width="1.5"/>
                <g transform="translate(76, 142)">
                  <polygon points="0,-7 -7,6 7,6" class="art-stroke" stroke-width="1.3"/>
                  <polygon points="0,-3 -3,3 3,3" class="art-stroke" stroke-width="1"/>
                </g>
                <g transform="translate(72, 182) rotate(10)">
                  <path d="M -13,0 C -7,-7 4,-6 10,0 C 4,6 -7,7 -13,0 Z" class="art-stroke" stroke-width="1.4"/>
                  <polygon points="9,0 15,-5 13,0 15,5" class="art-stroke" stroke-width="1.2"/>
                  <circle cx="-8" cy="-1.2" r="1.1" class="art-fill"/>
                  <path d="M -3,-4 C -1,0 -1,0 -3,4 M 2,-4 C 4,0 4,0 2,4" class="art-stroke" stroke-width="1"/>
                </g>
              </svg>
              <svg class="footprint-svg" viewBox="0 0 120 220" xmlns="http://www.w3.org/2000/svg">
                <use href="#foot-paint-shape" />
                <use href="#spiral" transform="translate(32, 26) scale(1.1)" />
                <use href="#spiral" transform="translate(56, 22) scale(0.75)" />
                <use href="#spiral" transform="translate(74, 28) scale(0.65)" />
                <use href="#spiral" transform="translate(88, 40) scale(0.55)" />
                <use href="#spiral" transform="translate(97, 56) scale(0.45)" />
                <g transform="translate(40, 68)" class="art-stroke" stroke-width="1.7">
                  <path d="M -7,0 H 7 M 0,-7 V 7" />
                  <path d="M 0,-7 H 7 M 7,0 V 7 M 0,7 H -7 M -7,0 V -7" />
                </g>
                <use href="#kalash" transform="translate(72, 74) scale(0.95)" />
                <g transform="translate(38, 102) rotate(-10)">
                  <path d="M 0,-11 C 6,-11 9,-4 7,3 C 5,9 2,13 0,15 C -2,13 -7,7 -7,1 C -8,-5 -5,-11 0,-11 Z" class="art-stroke" stroke-width="1.3"/>
                  <path d="M -5,-5 C -1,-7 3,-7 6,-4 M -6,0 C -1,-2 3,-2 6,1" class="art-stroke" stroke-width="1"/>
                </g>
                <g transform="translate(69, 106) rotate(8)">
                  <line x1="-4" y1="-12" x2="-4" y2="14" class="art-stroke" stroke-width="1.5"/>
                  <path d="M -4,-11 L 11,-2 L 3,-2 L 11,6 L -4,2 Z" class="art-stroke" stroke-width="1.3"/>
                </g>
                <g transform="translate(44, 140) rotate(8)">
                  <line x1="0" y1="-11" x2="0" y2="14" class="art-stroke" stroke-width="1.5"/>
                  <path d="M -6,-8 C -7,-1 -3,2 0,2 C 3,2 7,-1 6,-8" class="art-stroke" stroke-width="1.4"/>
                  <polygon points="0,-14 -1.8,-9 1.8,-9" class="art-fill"/>
                </g>
                <g transform="translate(62, 142)">
                  <circle cx="0" cy="0" r="4.5" class="art-stroke" stroke-width="1.3"/>
                  <g class="art-stroke" stroke-width="1.2">
                    <line x1="0" y1="-6.5" x2="0" y2="-9" />
                    <line x1="0" y1="6.5" x2="0" y2="9" />
                    <line x1="-6.5" y1="0" x2="-9" y2="0" />
                    <line x1="6.5" y1="0" x2="9" y2="0" />
                    <line x1="-4.6" y1="-4.6" x2="-6.5" y2="-6.5" />
                    <line x1="4.6" y1="-4.6" x2="6.5" y2="-6.5" />
                    <line x1="-4.6" y1="4.6" x2="-6.5" y2="6.5" />
                    <line x1="4.6" y1="4.6" x2="6.5" y2="6.5" />
                  </g>
                </g>
                <g transform="translate(48, 184)">
                  <path d="M 0,-13 C -5,-5 -5,3 0,9 C 5,3 5,-5 0,-13 Z" class="art-stroke" stroke-width="1.3"/>
                  <path d="M -1,8 C -8,5 -11,-3 -7,-10 C -3,-4 -2,2 -1,8 Z" class="art-stroke" stroke-width="1.2"/>
                  <path d="M 1,8 C 8,5 11,-3 7,-10 C 3,-4 2,2 1,8 Z" class="art-stroke" stroke-width="1.2"/>
                  <path d="M -3,8 C -12,8 -15,1 -12,-5 C -8,-2 -4,4 -3,8 Z" class="art-stroke" stroke-width="1.2"/>
                  <path d="M 3,8 C 12,8 15,1 12,-5 C 8,-2 4,4 3,8 Z" class="art-stroke" stroke-width="1.2"/>
                  <path d="M -9,9 C -3,12 3,12 9,9" class="art-stroke" stroke-width="1.3"/>
                </g>
              </svg>
            </span>
          </span>
        </span>
      </span>
    `;
  }

  function escapeHTML(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function initAuthLink() {
    const isSub =
      window.location.pathname.includes("/1stYearSub/") ||
      window.location.pathname.includes("/2ndYearSub/");
    const brandContainer = document.querySelector(".navbar-brand");
    if (brandContainer && !brandContainer.querySelector('img[src*="dlm.png"]')) {
      const sep = document.createElement("span");
      sep.style.cssText =
        "height: 18px; width: 1px; background: rgba(255, 255, 255, 0.15); margin: 0 10px; align-self: center;";
      const dlmLink = document.createElement("a");
      dlmLink.href = "https://itsme-blush.vercel.app";
      dlmLink.target = "_blank";
      dlmLink.rel = "noopener noreferrer";
      dlmLink.title = "BTechX is powered by DLM";
      dlmLink.style.cssText = "display: flex; align-items: center;";
      const dlmImg = document.createElement("img");
      dlmImg.src = isSub ? "../images/dlm.png" : "images/dlm.png";
      dlmImg.alt = "DLM Logo";
      dlmImg.style.cssText =
        "height: 24px; width: auto; opacity: 0.9; align-self: center; display: block;";
      dlmLink.appendChild(dlmImg);
      brandContainer.appendChild(sep);
      brandContainer.appendChild(dlmLink);
    }
    const baseLoginHref = isSub ? "../login.html" : "login.html";
    const rawRelPath = window.location.pathname.replace(/^\/+/, "") || "index.html";
    const currentReturnTarget = rawRelPath + (window.location.search || "") + (window.location.hash || "");
    const href =
      rawRelPath === "login.html" || rawRelPath === "welcome.html" || rawRelPath === "index.html"
        ? baseLoginHref
        : `${baseLoginHref}?next=${encodeURIComponent(currentReturnTarget)}`;
    const user = getAuthUser();
    const isLoggedIn = Boolean(user);

    if (!isLoggedIn && !(localStorage.getItem("btechx_guest") === "1" && sessionStorage.getItem("btechx_me_checked"))) {
      sessionStorage.setItem("btechx_me_checked", "1");
      fetch("/api/auth/me")
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data && data.user) {
            localStorage.removeItem("btechx_guest");
            localStorage.setItem("btechx_user", JSON.stringify(data.user));
            localStorage.setItem("btechx_access_token", "cookie");
            if (data.preferences && typeof data.preferences === "object" && window.BTechXThemeStore) {
              const p = {};
              if (typeof data.preferences.light_theme === "boolean") p.light_theme = data.preferences.light_theme;
              if (typeof data.preferences.minimal_mode === "boolean") p.minimal_mode = data.preferences.minimal_mode;
              if (Object.keys(p).length) window.BTechXThemeStore.save(p, data.user.id);
            }
            window.location.reload();
          }
        })
        .catch(() => {});
    }

    hideProtectedLinksIfGuest(isLoggedIn);
    if (isLoggedIn) {
      ensureFootprintDefs();
      let _syncInFlight = false;
      function clearClientSessionAndLogout() {
        try {
          localStorage.removeItem("btechx_access_token");
          localStorage.removeItem("btechx_user");
          localStorage.removeItem("btechx_drive_ok");
          localStorage.removeItem("btechx_drive_had_backup");
          sessionStorage.removeItem("btechx_cookie_synced");
          sessionStorage.removeItem("btechx_me_ts");
        } catch (e) {}
        document.documentElement.classList.remove("btechx-authed");
        const isProtected = /\/(paper|articles|xchat|profile|settings|video-viewer)\.html/i.test(
          window.location.pathname,
        );
        if (isProtected) {
          window.location.replace(href);
        } else {
          window.location.reload();
        }
      }

      function verifySessionWithServer(minGapMs) {
        if (_syncInFlight) return;
        const storedToken = localStorage.getItem("btechx_access_token");
        if (!storedToken) return;
        const lastSyncTs = Number(sessionStorage.getItem("btechx_me_ts") || "0");
        const needsSync =
          sessionStorage.getItem("btechx_cookie_synced") !== "1" ||
          Date.now() - lastSyncTs > (minGapMs || 30 * 1000);
        if (!needsSync) return;
        _syncInFlight = true;
        fetch("/api/auth/me", {
          headers: { Authorization: `Bearer ${storedToken}` },
          cache: "no-store",
        })
          .then(async (res) => {
            if (res.status === 401) {
              clearClientSessionAndLogout();
            } else if (res.ok) {
              sessionStorage.setItem("btechx_cookie_synced", "1");
              sessionStorage.setItem("btechx_me_ts", String(Date.now()));
              const data = await res.json().catch(() => null);
              if (data && data.user) {
                localStorage.setItem("btechx_user", JSON.stringify(data.user));
                if (data.preferences && typeof data.preferences === "object" && window.BTechXThemeStore) {
                  const p = {};
                  if (typeof data.preferences.light_theme === "boolean") p.light_theme = data.preferences.light_theme;
                  if (typeof data.preferences.minimal_mode === "boolean") p.minimal_mode = data.preferences.minimal_mode;
                  if (Object.keys(p).length) window.BTechXThemeStore.save(p, data.user.id);
                }
              }
            }
          })
          .catch(() => {})
          .finally(() => {
            _syncInFlight = false;
          });
      }

      verifySessionWithServer(30 * 1000);
      if (!window.__btechxSessionWatchAttached) {
        window.__btechxSessionWatchAttached = true;
        document.addEventListener("visibilitychange", () => {
          if (document.visibilityState === "visible" && getAuthUser()) {
            verifySessionWithServer(15 * 1000);
          }
        });
        window.addEventListener("focus", () => {
          if (getAuthUser()) verifySessionWithServer(15 * 1000);
        });
        setInterval(() => {
          if (document.visibilityState === "visible" && getAuthUser()) {
            verifySessionWithServer(30 * 1000);
          }
        }, 30 * 1000);
      }
    }

    const profileHref = isSub ? "../profile.html" : "profile.html";
    const navLinks = document.querySelector(".navbar-links");
    if (navLinks && !navLinks.querySelector(".nav-signin-btn, .nav-profile-wrapper")) {
      if (isLoggedIn) {
        const initial = (user.name || user.email || "U")
          .trim()
          .charAt(0)
          .toUpperCase();
        const wrapper = document.createElement("div");
        wrapper.className = "nav-profile-wrapper";
        const safeName = escapeHTML(user.name || "Student");
        const safeEmail = escapeHTML(user.email || "");
        wrapper.innerHTML = `
          <button type="button" class="nav-profile-btn" id="navProfileBtn" data-no-throttle="1" title="${safeName}" aria-label="Profile" aria-expanded="false">${createFlipAvatarHTML(initial)}</button>
          <div class="nav-profile-popover" id="navProfilePopover">
            <div class="nav-profile-info">
              <strong>${safeName}</strong>
              <span>${safeEmail}</span>
            </div>
            <a href="${profileHref}" class="nav-profile-link"><i class="fas fa-sliders-h"></i> Settings</a>
            <button type="button" class="nav-profile-signout" id="navSignOutBtn">Sign Out</button>
          </div>
        `;
        navLinks.appendChild(wrapper);

        const pBtn = wrapper.querySelector("#navProfileBtn");
        const pPop = wrapper.querySelector("#navProfilePopover");
        const signOutBtn = wrapper.querySelector("#navSignOutBtn");

        pBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          const open = pPop.classList.toggle("open");
          pBtn.setAttribute("aria-expanded", open ? "true" : "false");
        });

        document.addEventListener("click", (e) => {
          if (!wrapper.contains(e.target)) {
            pPop.classList.remove("open");
            pBtn.setAttribute("aria-expanded", "false");
          }
        });

        function performInstantSignOut(btn) {
          if (btn) btn.disabled = true;
          try {
            localStorage.removeItem("btechx_access_token");
            localStorage.removeItem("btechx_user");
            sessionStorage.removeItem("btechx_cookie_synced");
            sessionStorage.removeItem("btechx_me_ts");
            if ("caches" in window) caches.delete("btechx-xchat-cache-v1").catch(() => {});
          } catch (e) {}
          const sep = baseLoginHref.includes("?") ? "&" : "?";
          const targetUrl = `${baseLoginHref}${sep}logged_out=1`;
          const logoutReq = fetch("/api/auth/logout", {
            method: "POST",
            credentials: "same-origin",
            keepalive: true,
          }).catch(() => {});
          Promise.race([
            logoutReq,
            new Promise((resolve) => setTimeout(resolve, 250)),
          ]).finally(() => {
            window.location.replace(targetUrl);
          });
        }

        signOutBtn.addEventListener("click", () => performInstantSignOut(signOutBtn));
      } else {
        const signInBtn = document.createElement("a");
        signInBtn.href = href;
        signInBtn.className = "nav-signin-btn";
        signInBtn.textContent = "Sign In";
        navLinks.appendChild(signInBtn);
      }
    }

    const navContainer = document.querySelector(".navbar-inner, .navbar-container");
    const navToggleEl = document.getElementById("navToggle");
    if (
      navContainer &&
      navToggleEl &&
      !navContainer.querySelector(".mobile-nav-signin, .mobile-nav-avatar")
    ) {
      if (isLoggedIn) {
        const mInitial = (user.name || user.email || "U")
          .trim()
          .charAt(0)
          .toUpperCase();
        const mAvatar = document.createElement("button");
        mAvatar.type = "button";
        mAvatar.className = "mobile-nav-avatar";
        mAvatar.innerHTML = createFlipAvatarHTML(mInitial);
        mAvatar.setAttribute("aria-label", "Account menu");
        mAvatar.addEventListener("click", () => navToggleEl.click());
        navContainer.insertBefore(mAvatar, navToggleEl);
      } else {
        const mSignIn = document.createElement("a");
        mSignIn.href = href;
        mSignIn.className = "mobile-nav-signin";
        mSignIn.textContent = "Sign In";
        navContainer.insertBefore(mSignIn, navToggleEl);
      }
    }

    const isMobileOrApp =
      Boolean(window.Capacitor) ||
      /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent || "") ||
      (window.matchMedia && window.matchMedia("(max-width: 1024px), (hover: none) and (pointer: coarse)").matches);

    const mobilePanel = document.querySelector(".mobile-menu-panel");
    if (mobilePanel) {
      mobilePanel.querySelectorAll('a[href*="paper.html"]').forEach((el) => el.remove());
    }
    if (isMobileOrApp) {
      document.querySelectorAll('a[href*="paper.html"]').forEach((el) => {
        const li = el.closest("li");
        if (li) li.remove();
        else el.remove();
      });
    }
    if (mobilePanel && !mobilePanel.querySelector(".mobile-auth-section")) {
      const termsHref = isSub ? "../terms.html" : "terms.html";
      const privacyHref = isSub ? "../privacy.html" : "privacy.html";
      const section = document.createElement("div");
      section.className = "mobile-auth-section";

      if (isLoggedIn) {
        const initial = (user.name || user.email || "U")
          .trim()
          .charAt(0)
          .toUpperCase();
        section.innerHTML = `
          <div class="mobile-auth-actions" id="mobileAuthActions" hidden>
            <a href="${profileHref}" class="mobile-auth-settings"><i class="fas fa-sliders-h"></i> Settings</a>
            <button type="button" class="mobile-auth-signout" id="mobileSignOutBtn">Sign Out</button>
          </div>
          <button type="button" class="mobile-auth-card mobile-auth-trigger" id="mobileAuthTrigger" data-no-throttle="1" aria-expanded="false">
            <div class="mobile-auth-avatar">${createFlipAvatarHTML(initial)}</div>
            <div class="mobile-auth-meta">
              <strong>${escapeHTML(user.name || "Student")}</strong>
              <span>${escapeHTML(user.email || "")}</span>
            </div>
            <i class="fas fa-chevron-up mobile-auth-chevron" aria-hidden="true"></i>
          </button>
          <div class="mobile-legal-links">
            <a href="${termsHref}">Terms</a>
            <span>&middot;</span>
            <a href="${privacyHref}">Privacy</a>
          </div>
        `;
        mobilePanel.appendChild(section);
        const mTrigger = section.querySelector("#mobileAuthTrigger");
        const mActions = section.querySelector("#mobileAuthActions");
        if (mTrigger && mActions) {
          mTrigger.addEventListener("click", () => {
            const isOpen = mActions.hidden;
            mActions.hidden = !isOpen;
            mTrigger.setAttribute("aria-expanded", isOpen ? "true" : "false");
          });
        }
        const mSignOut = section.querySelector("#mobileSignOutBtn");
        if (mSignOut) {
          mSignOut.addEventListener("click", () => {
            mSignOut.disabled = true;
            try {
              localStorage.removeItem("btechx_access_token");
              localStorage.removeItem("btechx_user");
              sessionStorage.removeItem("btechx_cookie_synced");
              sessionStorage.removeItem("btechx_me_ts");
              if ("caches" in window) caches.delete("btechx-xchat-cache-v1").catch(() => {});
            } catch (e) {}
            const sep = baseLoginHref.includes("?") ? "&" : "?";
            const targetUrl = `${baseLoginHref}${sep}logged_out=1`;
            const logoutReq = fetch("/api/auth/logout", {
              method: "POST",
              credentials: "same-origin",
              keepalive: true,
            }).catch(() => {});
            Promise.race([
              logoutReq,
              new Promise((resolve) => setTimeout(resolve, 250)),
            ]).finally(() => {
              window.location.replace(targetUrl);
            });
          });
        }
      } else {
        section.innerHTML = `
          <a href="${href}" class="mobile-auth-cta">Sign In</a>
          <div class="mobile-legal-links">
            <a href="${termsHref}">Terms</a>
            <span>&middot;</span>
            <a href="${privacyHref}">Privacy</a>
          </div>
        `;
        mobilePanel.appendChild(section);
      }
    }
  }

  if (getAuthUser()) {
    document.documentElement.classList.add("btechx-authed");
  }

  // BFCache Security Guard: if user logged out or switched to guest and pressed Back (Alt+Left / Ctrl+Left),
  // immediately strip stale logged-in UI and redirect/reload.
  window.addEventListener("pageshow", (e) => {
    const nowUser = getAuthUser();
    const isProtected = /\/(paper|articles|xchat|profile|settings|video-viewer)\.html/i.test(
      window.location.pathname,
    );
    const hadAuthedUi =
      document.documentElement.classList.contains("btechx-authed") ||
      Boolean(document.querySelector(".nav-profile-wrapper, .mobile-nav-avatar"));

    if (!nowUser && (hadAuthedUi || (e.persisted && isProtected))) {
      document.documentElement.classList.remove("btechx-authed");
      if (isProtected) {
        const isSub =
          window.location.pathname.includes("/1stYearSub/") ||
          window.location.pathname.includes("/2ndYearSub/");
        const baseLogin = isSub ? "../login.html" : "login.html";
        const rel =
          (window.location.pathname.replace(/^\/+/, "") || "index.html") +
          (window.location.search || "");
        window.location.replace(`${baseLogin}?next=${encodeURIComponent(rel)}`);
      } else {
        window.location.reload();
      }
    }
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAuthLink);
  } else {
    initAuthLink();
  }

  // Fast navigation: prefetch public internal .html pages on hover/touch (skip on Data Saver / 2G)
  const _prefetched = new Set();
  function isLowBandwidth() {
    try {
      const conn = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
      if (!conn) return false;
      return Boolean(conn.saveData) || conn.effectiveType === "slow-2g" || conn.effectiveType === "2g";
    } catch (e) {
      return false;
    }
  }
  function prefetchPage(link) {
    if (!link || !link.href || isLowBandwidth()) return;
    try {
      const url = new URL(link.href, window.location.origin);
      if (url.origin !== window.location.origin) return;
      const p = url.pathname.toLowerCase();
      if (!p.endsWith(".html") && p !== "/") return;
      if (/(paper|articles|xchat|settings|video-viewer)\.html$/.test(p)) return;
      if (url.pathname === window.location.pathname) return;
      if (_prefetched.has(url.href)) return;
      _prefetched.add(url.href);
      const pf = document.createElement("link");
      pf.rel = "prefetch";
      pf.href = url.href;
      document.head.appendChild(pf);
    } catch (e) {}
  }

  ["pointerenter", "touchstart"].forEach((evt) => {
    document.addEventListener(
      evt,
      (e) => {
        const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
        if (a) prefetchPage(a);
      },
      { passive: true, capture: true },
    );
  });

  // Global UI click rate-limiter: blocks rapid double/spam clicks on action buttons
  (function initClickRateLimiter() {
    const _clickHistory = new WeakMap();
    const _blockedUntil = new WeakMap();

    document.addEventListener(
      "click",
      (e) => {
        if (!e.isTrusted) return;
        const target =
          e.target && e.target.closest
            ? e.target.closest('button, [role="button"], input[type="submit"]')
            : null;
        if (!target || target.disabled || target.dataset.noThrottle === "1") return;

        const now = Date.now();
        const blockedEnd = _blockedUntil.get(target) || 0;
        if (now < blockedEnd) {
          e.preventDefault();
          e.stopImmediatePropagation();
          return;
        }

        const customCooldown = parseInt(target.dataset.cooldown || "0", 10);
        const minGap = Number.isFinite(customCooldown) && customCooldown > 0 ? customCooldown : 450;
        const times = (_clickHistory.get(target) || []).filter((t) => now - t < 2000);
        const last = times.length ? times[times.length - 1] : 0;

        if (last && now - last < minGap) {
          e.preventDefault();
          e.stopImmediatePropagation();
          return;
        }

        if (times.length >= 6) {
          _blockedUntil.set(target, now + 1500);
          e.preventDefault();
          e.stopImmediatePropagation();
          return;
        }

        times.push(now);
        _clickHistory.set(target, times);
      },
      true,
    );
  })();

  // Weekly profile completion reminder (only when Year, Course, or Branch is blank, at most once per 7 days)
  (function initProfileUpdateReminder() {
    try {
      const p = window.location.pathname.toLowerCase();
      if (p.endsWith("profile.html") || p.endsWith("settings.html") || p.endsWith("login.html") || p.endsWith("welcome.html")) return;
      const token = localStorage.getItem("btechx_access_token");
      const rawUser = localStorage.getItem("btechx_user");
      if (!token || !rawUser || localStorage.getItem("btechx_guest") === "1") return;
      const u = JSON.parse(rawUser);
      if (!u || !u.id) return;

      const missing = ![1, 2, 3, 4].includes(Number(u.year)) || !String(u.course || "").trim() || !String(u.branch || "").trim();
      if (!missing) return;

      const ONE_WEEK_MS = 7 * 24 * 60 * 60 * 1000;
      const key = `btechx_profile_nudge_at_${u.id}`;
      const last = Number(localStorage.getItem(key) || "0");
      if (last && Date.now() - last < ONE_WEEK_MS) return;

      setTimeout(() => {
        if (document.getElementById("btechxProfileNudge")) return;
        localStorage.setItem(key, String(Date.now()));
        const isSubDir = /\/(1stYearSub|2ndYearSub)\//i.test(window.location.pathname);
        const targetHref = isSubDir ? "../profile.html" : "profile.html";

        const toast = document.createElement("div");
        toast.id = "btechxProfileNudge";
        toast.setAttribute("role", "status");
        toast.style.cssText = [
          "position:fixed",
          "right:18px",
          "bottom:18px",
          "z-index:9999",
          "max-width:330px",
          "padding:14px 16px",
          "border-radius:14px",
          "background:rgba(15,15,18,0.96)",
          "border:1px solid rgba(255,255,255,0.18)",
          "box-shadow:0 16px 40px rgba(0,0,0,0.55)",
          "backdrop-filter:blur(12px)",
          "color:#f4f4f5",
          "font-family:Inter,Poppins,sans-serif",
          "font-size:13px",
          "line-height:1.45",
        ].join(";");
        toast.innerHTML = `
          <div style="font-weight:700;color:#fff;margin-bottom:4px;">Complete your profile</div>
          <div style="color:#a1a1aa;margin-bottom:10px;">Add your Year, Course, and Branch in Settings whenever you're ready.</div>
          <div style="display:flex;gap:8px;align-items:center;">
            <a href="${targetHref}" style="padding:7px 12px;border-radius:8px;background:#fff;color:#09090b;font-weight:700;font-size:12px;text-decoration:none;">Update Profile</a>
            <button type="button" id="btechxNudgeDismiss" style="padding:7px 11px;border-radius:8px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);color:#e4e4e7;font-size:12px;cursor:pointer;">Later</button>
          </div>
        `;
        document.body.appendChild(toast);
        const close = () => { if (toast.parentNode) toast.parentNode.removeChild(toast); };
        const dismissBtn = toast.querySelector("#btechxNudgeDismiss");
        if (dismissBtn) dismissBtn.addEventListener("click", close);
      }, 1800);
    } catch (e) {}
  })();

  (function maybeShowDriveBackupReminder() {
    try {
      if (window.innerWidth <= 1024) return;
      if (/Android|iPhone|iPad|iPod|Mobile|Tablet/i.test(navigator.userAgent || "")) return;
      if (window.matchMedia("(hover: none) and (pointer: coarse)").matches) return;
      const token = localStorage.getItem("btechx_access_token");
      const rawUser = localStorage.getItem("btechx_user");
      if (!token || !rawUser || localStorage.getItem("btechx_guest") === "1") return;
      const user = JSON.parse(rawUser);
      const uid = user && (user.id || user.email) ? String(user.id || user.email).toLowerCase() : "";
      if (!uid) return;
      if (window.location.pathname.toLowerCase().includes("login.html")) return;

      const FIVE_HOURS_MS = 5 * 60 * 60 * 1000;
      const remindKey = `btechx_drive_remind_${uid}`;

      async function checkAndNotify() {
        try {
          if (document.getElementById("btechxDriveNudge") || document.getElementById("btechxProfileNudge")) return;
          const lastShown = Number(localStorage.getItem(remindKey) || "0");
          if (lastShown && Date.now() - lastShown < FIVE_HOURS_MS) return;

          const res = await fetch("/api/xchat/drive/status");
          if (!res.ok) return;
          const st = await res.json().catch(() => ({}));
          if (st.connected) return;

          localStorage.setItem(remindKey, String(Date.now()));
          const toast = document.createElement("div");
          toast.id = "btechxDriveNudge";
          toast.setAttribute("role", "status");
          toast.style.cssText = [
            "position:fixed",
            "right:18px",
            "bottom:18px",
            "z-index:9999",
            "max-width:340px",
            "padding:14px 16px",
            "border-radius:14px",
            "background:rgba(15,15,18,0.96)",
            "border:1px solid rgba(255,255,255,0.18)",
            "box-shadow:0 16px 40px rgba(0,0,0,0.55)",
            "backdrop-filter:blur(12px)",
            "color:#f4f4f5",
            "font-family:Inter,Poppins,sans-serif",
            "font-size:13px",
            "line-height:1.45",
          ].join(";");
          toast.innerHTML = `
            <div style="font-weight:700;color:#fff;margin-bottom:4px;"><i class="fab fa-google-drive" style="margin-right:6px;"></i>Connect Google Drive for XChat</div>
            <div style="color:#a1a1aa;margin-bottom:10px;">Link your Google Drive backup to keep receiving new XChat updates and never lose your chats.</div>
            <div style="display:flex;gap:8px;align-items:center;">
              <button type="button" id="btechxDriveConnectBtn" style="padding:7px 12px;border-radius:8px;background:#fff;color:#09090b;font-weight:700;font-size:12px;border:none;cursor:pointer;">Connect Drive</button>
              <button type="button" id="btechxDriveDismissBtn" style="padding:7px 11px;border-radius:8px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);color:#e4e4e7;font-size:12px;cursor:pointer;">Later</button>
            </div>
          `;
          document.body.appendChild(toast);
          toast.querySelector("#btechxDriveDismissBtn")?.addEventListener("click", () => {
            localStorage.setItem(remindKey, String(Date.now()));
            if (toast.parentNode) toast.parentNode.removeChild(toast);
          });
          toast.querySelector("#btechxDriveConnectBtn")?.addEventListener("click", async () => {
            try {
              const r = await fetch("/api/xchat/drive/connect");
              const d = await r.json().catch(() => ({}));
              if (r.ok && d.url) window.location.href = d.url;
              else window.location.href = "/xchat.html";
            } catch (e) {
              window.location.href = "/xchat.html";
            }
          });
        } catch (e) {}
      }

      setTimeout(checkAndNotify, 2600);
      setInterval(checkAndNotify, FIVE_HOURS_MS);
    } catch (e) {}
  })();

  (function maybeShowMobileApkPrompt() {
    try {
      if (window.Capacitor) return;
      const ua = navigator.userAgent || "";
      const isAndroidMobile = /Android/i.test(ua) && window.innerWidth <= 900;
      if (!isAndroidMobile) return;
      if (window.location.pathname.toLowerCase().includes("login.html")) return;

      const ONE_DAY_MS = 24 * 60 * 60 * 1000;
      const key = "btechx_apk_prompt_ts";
      const last = Number(localStorage.getItem(key) || "0");
      if (last && Date.now() - last < ONE_DAY_MS) return;

      setTimeout(() => {
        try {
          if (document.getElementById("btechxApkPrompt")) return;
          localStorage.setItem(key, String(Date.now()));
          const banner = document.createElement("div");
          banner.id = "btechxApkPrompt";
          banner.setAttribute("role", "dialog");
          banner.style.cssText = [
            "position:fixed",
            "left:14px",
            "right:14px",
            "bottom:14px",
            "z-index:9998",
            "padding:14px 16px",
            "border-radius:14px",
            "background:rgba(15,15,18,0.97)",
            "border:1px solid rgba(255,255,255,0.18)",
            "box-shadow:0 16px 40px rgba(0,0,0,0.6)",
            "backdrop-filter:blur(12px)",
            "color:#f4f4f5",
            "font-family:Inter,Poppins,sans-serif",
            "font-size:13px",
            "line-height:1.45",
          ].join(";");
          banner.innerHTML = `
            <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px;">
              <div>
                <div style="font-weight:700;color:#fff;margin-bottom:3px;"><i class="fab fa-android" style="margin-right:6px;color:#4ade80;"></i>Get BTechX Android App</div>
                <div style="color:#a1a1aa;font-size:12px;">Install the BTechX APK for faster access to notes, syllabus &amp; papers.</div>
              </div>
              <button type="button" id="btechxApkClose" aria-label="Close" style="background:transparent;border:none;color:#a1a1aa;font-size:18px;line-height:1;cursor:pointer;padding:2px;">&times;</button>
            </div>
            <div style="display:flex;gap:8px;margin-top:10px;">
              <a href="https://github.com/devakalpyrate/yourclg/releases/latest/download/BTechX.apk" download="BTechX.apk" style="padding:7px 14px;border-radius:8px;background:#fff;color:#09090b;font-weight:700;font-size:12px;text-decoration:none;">Download APK</a>
              <button type="button" id="btechxApkLater" style="padding:7px 12px;border-radius:8px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);color:#e4e4e7;font-size:12px;cursor:pointer;">Later</button>
            </div>
          `;
          document.body.appendChild(banner);
          const closeBanner = () => {
            localStorage.setItem(key, String(Date.now()));
            if (banner.parentNode) banner.parentNode.removeChild(banner);
          };
          banner.querySelector("#btechxApkClose")?.addEventListener("click", closeBanner);
          banner.querySelector("#btechxApkLater")?.addEventListener("click", closeBanner);
        } catch (e) {}
      }, 2200);
    } catch (e) {}
  })();

  if ("serviceWorker" in navigator && !window.Capacitor) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  // Capacitor Android In-App APK Update Prompt (compares App.getInfo().build against version.json apkVersion)
  (function initCapApkUpdater() {
    try {
      const cap = window.Capacitor;
      const appPlugin = cap && cap.Plugins && cap.Plugins.App;
      if (!cap || !appPlugin || typeof appPlugin.getInfo !== "function") return;
      if (sessionStorage.getItem("btechx_apk_checked") === "1") return;
      sessionStorage.setItem("btechx_apk_checked", "1");

      setTimeout(async () => {
        try {
          const info = await appPlugin.getInfo();
          const installedBuild = Number((info && info.build) || 0);
          if (!installedBuild) return;

          const res = await fetch("/version.json?_t=" + Date.now(), { cache: "no-store" });
          if (!res.ok) return;
          const data = await res.json();
          const remoteBuild = Number((data && data.apkVersion) || 0);
          if (!remoteBuild || remoteBuild <= installedBuild) return;

          const snoozeKey = "btechx_apk_upd_snooze_" + remoteBuild;
          const lastSnooze = Number(localStorage.getItem(snoozeKey) || "0");
          if (lastSnooze && Date.now() - lastSnooze < 12 * 60 * 60 * 1000) return;

          const apkUrl =
            (data && data.apkUrl) ||
            "https://github.com/devakalpyrate/yourclg/releases/latest/download/BTechX.apk";
          const verLabel = data && data.apkVersionName ? "v" + data.apkVersionName : "New Version";

          if (document.getElementById("btechxApkUpdateCard")) return;
          const card = document.createElement("div");
          card.id = "btechxApkUpdateCard";
          card.setAttribute("role", "dialog");
          card.setAttribute("aria-label", "App update available");
          card.style.cssText = [
            "position:fixed",
            "left:14px",
            "right:14px",
            "bottom:16px",
            "z-index:99999",
            "padding:14px 16px",
            "border-radius:14px",
            "background:rgba(15,15,19,0.97)",
            "border:1px solid rgba(255,255,255,0.18)",
            "box-shadow:0 16px 40px rgba(0,0,0,0.6)",
            "color:#f4f4f5",
            "font-family:'Inter',sans-serif",
          ].join(";");
          card.innerHTML = `
            <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px;">
              <div>
                <div style="font-size:14px;font-weight:700;color:#fff;">Update Available (${escapeHTML(verLabel)})</div>
                <div style="font-size:12px;color:#a1a1aa;margin-top:3px;">A newer, faster version of BTechX is ready to install.</div>
              </div>
              <button type="button" id="btechxApkUpdClose" aria-label="Close" style="background:transparent;border:none;color:#a1a1aa;font-size:18px;line-height:1;cursor:pointer;padding:2px;">&times;</button>
            </div>
            <div style="display:flex;gap:8px;margin-top:12px;">
              <button type="button" id="btechxApkUpdNow" style="padding:8px 14px;border-radius:8px;background:#fff;color:#09090b;font-weight:700;font-size:12px;border:none;cursor:pointer;">Update Now</button>
              <button type="button" id="btechxApkUpdLater" style="padding:8px 12px;border-radius:8px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);color:#e4e4e7;font-size:12px;cursor:pointer;">Later</button>
            </div>
          `;
          document.body.appendChild(card);

          const dismiss = () => {
            try { localStorage.setItem(snoozeKey, String(Date.now())); } catch (e) {}
            if (card.parentNode) card.parentNode.removeChild(card);
          };
          card.querySelector("#btechxApkUpdClose")?.addEventListener("click", dismiss);
          card.querySelector("#btechxApkUpdLater")?.addEventListener("click", dismiss);
          card.querySelector("#btechxApkUpdNow")?.addEventListener("click", async () => {
            try {
              if (cap.Plugins.Browser && typeof cap.Plugins.Browser.open === "function") {
                await cap.Plugins.Browser.open({ url: apkUrl });
              } else {
                window.open(apkUrl, "_blank", "noopener,noreferrer");
              }
            } catch (e) {
              window.location.href = apkUrl;
            }
          });
        } catch (e) {}
      }, 1500);
    } catch (e) {}
  })();

  // Global Button/Link Loading Indicator & Hover/Touch Prefetch for Fast Page Loads
  (function initFastNavAndLoader() {
    const prefetched = new Set();
    let loaderEl = null;

    function getLoader() {
      if (!loaderEl) {
        loaderEl = document.getElementById("btechxTopLoader");
        if (!loaderEl && document.body) {
          loaderEl = document.createElement("div");
          loaderEl.id = "btechxTopLoader";
          loaderEl.setAttribute("aria-hidden", "true");
          document.body.appendChild(loaderEl);
        }
      }
      return loaderEl;
    }

    function startLoader() {
      const bar = getLoader();
      if (!bar) return;
      bar.style.transform = "scaleX(0.08)";
      bar.classList.add("is-active");
      requestAnimationFrame(() => {
        bar.style.transform = "scaleX(0.84)";
      });
    }

    function resetLoader() {
      if (loaderEl) {
        loaderEl.classList.remove("is-active");
        loaderEl.style.transform = "scaleX(0)";
      }
      document.querySelectorAll(".is-nav-loading").forEach((el) => {
        el.classList.remove("is-nav-loading");
      });
    }

    function getInternalNavUrl(anchor) {
      if (!anchor || anchor.tagName !== "A") return null;
      const href = anchor.getAttribute("href");
      if (!href || href.startsWith("#") || href.startsWith("javascript:") || href.startsWith("mailto:") || href.startsWith("tel:")) {
        return null;
      }
      if (anchor.hasAttribute("download")) return null;
      if (anchor.target && anchor.target !== "_self") return null;
      try {
        const url = new URL(href, window.location.href);
        if (url.origin !== window.location.origin) return null;
        if (url.pathname === window.location.pathname && url.hash) return null;
        return url;
      } catch (e) {
        return null;
      }
    }

    function prefetchUrl(anchor) {
      if (prefetched.size >= 16) return;
      const url = getInternalNavUrl(anchor);
      if (!url || !/\.html$/i.test(url.pathname)) return;
      if (url.pathname.includes("/api/") || prefetched.has(url.href)) return;
      prefetched.add(url.href);
      const link = document.createElement("link");
      link.rel = "prefetch";
      link.as = "document";
      link.href = url.href;
      document.head.appendChild(link);
    }

    document.addEventListener("pointerenter", (e) => {
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (a) prefetchUrl(a);
    }, { capture: true, passive: true });

    document.addEventListener("touchstart", (e) => {
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (a) prefetchUrl(a);
    }, { capture: true, passive: true });

    document.addEventListener("click", (e) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (!a) return;
      const url = getInternalNavUrl(a);
      if (!url) return;
      a.classList.add("is-nav-loading");
      startLoader();
    });

    window.addEventListener("pageshow", resetLoader);
  })();

  // Cross-tab Auto-Refresh & Auth Sync (logout/login in one tab reloads other open tabs on return)
  (function initCrossTabAuthSync() {
    let initialSignedIn = false;
    try {
      initialSignedIn = Boolean(
        localStorage.getItem("btechx_user") && localStorage.getItem("btechx_access_token"),
      );
    } catch (e) {}

    let reloading = false;
    let pendingReload = false;
    let lastVerifyAt = 0;

    function triggerAuthReload() {
      if (reloading) return;
      if (document.hidden) {
        pendingReload = true;
        return;
      }
      reloading = true;
      window.location.reload();
    }

    function hasLocalSession() {
      try {
        return Boolean(
          localStorage.getItem("btechx_user") && localStorage.getItem("btechx_access_token"),
        );
      } catch (e) {
        return initialSignedIn;
      }
    }

    function clearLocalSession() {
      try {
        localStorage.removeItem("btechx_access_token");
        localStorage.removeItem("btechx_token");
        localStorage.removeItem("btechx_user");
      } catch (e) {}
    }

    window.addEventListener("storage", (e) => {
      if (!e || !e.key) return;
      if (e.key === "btechx_user" || e.key === "btechx_access_token") {
        const nowSignedIn = hasLocalSession();
        if (initialSignedIn && !nowSignedIn) {
          triggerAuthReload();
        } else if (!initialSignedIn && nowSignedIn) {
          triggerAuthReload();
        } else if (initialSignedIn && nowSignedIn && e.key === "btechx_user" && e.oldValue !== e.newValue) {
          try {
            const prevId = e.oldValue ? JSON.parse(e.oldValue).id : "";
            const nextId = e.newValue ? JSON.parse(e.newValue).id : "";
            if (prevId && nextId && prevId !== nextId) triggerAuthReload();
          } catch (err) {}
        }
      }
    });

    if (typeof BroadcastChannel === "function") {
      try {
        const ch = new BroadcastChannel("btechx_auth_sync");
        ch.addEventListener("message", (ev) => {
          if (ev && ev.data && (ev.data.type === "logout" || ev.data.type === "login")) {
            triggerAuthReload();
          }
        });
      } catch (e) {}
    }

    async function verifySessionOnReturn() {
      if (reloading || document.hidden) return;
      const nowSignedIn = hasLocalSession();
      if (pendingReload || (initialSignedIn && !nowSignedIn)) {
        triggerAuthReload();
        return;
      }
      if (!nowSignedIn) return;
      initialSignedIn = true;
      const now = Date.now();
      if (now - lastVerifyAt < 3000) return;
      lastVerifyAt = now;
      try {
        const res = await fetch("/api/auth/me", {
          credentials: "same-origin",
          cache: "no-store",
        });
        if (res.status === 401) {
          clearLocalSession();
          triggerAuthReload();
          return;
        }
        if (res.ok) {
          const data = await res.json().catch(() => null);
          if (data && (data.authenticated === false || !data.user)) {
            clearLocalSession();
            triggerAuthReload();
          }
        }
      } catch (e) {}
    }

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) verifySessionOnReturn();
    });
    window.addEventListener("focus", verifySessionOnReturn);
    window.addEventListener("pageshow", (e) => {
      if (e && e.persisted) verifySessionOnReturn();
    });
  })();
})();

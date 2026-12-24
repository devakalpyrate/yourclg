(function () {
  const urlTab = new URLSearchParams(window.location.search).get("tab");
  const hashLower = (window.location.hash || "").toLowerCase();
  const hashTab = hashLower.includes("terms")
    ? "terms"
    : hashLower.includes("sys") || hashLower.includes("model")
      ? "system"
      : "";
  const defaultTab =
    urlTab === "terms" || urlTab === "privacy" || urlTab === "system"
      ? urlTab
      : hashTab || document.body.dataset.defaultTab || "privacy";
  const tabs = document.querySelectorAll(".legal-tab[data-tab]");
  const panels = document.querySelectorAll(".legal-panel[data-panel]");
  const tocList = document.getElementById("legalTocList");
  const tocBox = document.getElementById("legalToc");
  const tocToggle = document.getElementById("legalTocToggle");
  const tocCurrentLabel = document.getElementById("legalTocCurrent");
  const searchInput = document.getElementById("legalSearchInput");
  const readTimeEl = document.getElementById("legalReadTime");
  const printBtn = document.getElementById("legalPrintBtn");
  const themeBtn = document.getElementById("legalThemeBtn");

  let activeTab = defaultTab;

  function applyTheme(isLight) {
    document.documentElement.classList.toggle("legal-light", isLight);
    if (themeBtn) {
      themeBtn.innerHTML = isLight
        ? '<i class="fas fa-moon"></i> Dark'
        : '<i class="fas fa-sun"></i> Light';
    }
  }

  try {
    const savedTheme = localStorage.getItem("btechx_legal_theme");
    if (savedTheme === "light") applyTheme(true);
    else if (savedTheme === "dark") applyTheme(false);
    else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      applyTheme(true);
    }
  } catch (e) {}

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const nextLight = !document.documentElement.classList.contains("legal-light");
      applyTheme(nextLight);
      try {
        localStorage.setItem("btechx_legal_theme", nextLight ? "light" : "dark");
      } catch (e) {}
    });
  }

  if (printBtn) {
    printBtn.addEventListener("click", () => window.print());
  }

  if (tocToggle && tocBox) {
    tocToggle.addEventListener("click", () => {
      tocBox.classList.toggle("open");
    });
  }

  function getActivePanel() {
    return document.querySelector(`.legal-panel[data-panel="${activeTab}"]`);
  }

  function buildToc() {
    const panel = getActivePanel();
    if (!panel || !tocList) return;
    const sections = Array.from(panel.querySelectorAll(".legal-section:not(.is-hidden)"));
    tocList.innerHTML = "";
    sections.forEach((sec, idx) => {
      const h2 = sec.querySelector("h2");
      if (!h2) return;
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = `#${sec.id}`;
      a.textContent = h2.textContent.trim();
      if (idx === 0) a.classList.add("active");
      a.addEventListener("click", () => {
        if (tocBox) tocBox.classList.remove("open");
      });
      li.appendChild(a);
      tocList.appendChild(li);
    });
    if (tocCurrentLabel && sections[0]) {
      const firstH2 = sections[0].querySelector("h2");
      if (firstH2) tocCurrentLabel.textContent = firstH2.textContent.trim();
    }
  }

  function updateReadTime() {
    const panel = getActivePanel();
    if (!panel || !readTimeEl) return;
    const words = (panel.innerText || "").trim().split(/\s+/).filter(Boolean).length;
    const mins = Math.max(1, Math.ceil(words / 200));
    readTimeEl.textContent = `${mins} min read`;
  }

  function switchTab(tabName) {
    activeTab = tabName;
    tabs.forEach((btn) => {
      btn.setAttribute("aria-selected", btn.dataset.tab === tabName ? "true" : "false");
    });
    panels.forEach((p) => {
      p.hidden = p.dataset.panel !== tabName;
    });
    if (searchInput) {
      searchInput.value = "";
      filterSections("");
    }
    buildToc();
    updateReadTime();
    observeSections();
  }

  function filterSections(query) {
    const panel = getActivePanel();
    if (!panel) return;
    const q = (query || "").trim().toLowerCase();
    const sections = panel.querySelectorAll(".legal-section");
    let visibleCount = 0;
    sections.forEach((sec) => {
      const match = !q || sec.innerText.toLowerCase().includes(q);
      sec.classList.toggle("is-hidden", !match);
      if (match) visibleCount++;
    });
    const emptyEl = panel.querySelector(".legal-empty-search");
    if (emptyEl) emptyEl.style.display = visibleCount === 0 ? "block" : "none";
    buildToc();
  }

  if (searchInput) {
    searchInput.addEventListener("input", (e) => filterSections(e.target.value));
  }

  tabs.forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  let observer = null;
  function observeSections() {
    if (observer) observer.disconnect();
    const panel = getActivePanel();
    if (!panel || !("IntersectionObserver" in window)) return;
    const sections = panel.querySelectorAll(".legal-section:not(.is-hidden)");
    observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          const id = entry.target.id;
          tocList.querySelectorAll("a").forEach((a) => {
            const isAct = a.getAttribute("href") === `#${id}`;
            a.classList.toggle("active", isAct);
            if (isAct && tocCurrentLabel) {
              tocCurrentLabel.textContent = a.textContent;
            }
          });
        });
      },
      { rootMargin: "-20% 0px -65% 0px", threshold: 0 },
    );
    sections.forEach((sec) => observer.observe(sec));
  }

  switchTab(defaultTab);

  const back = document.getElementById("backLink");
  if (back && !document.referrer) {
    back.setAttribute("href", "index.html");
  }
})();

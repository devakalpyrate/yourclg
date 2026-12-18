// BTechX - Central Drive PDF Viewer Routing & Scroll Position Memory Logic (v19.8)
(function () {
  // 1. Scroll Position Restoration when returning from viewer.html
  function restorePreviousScroll() {
    try {
      const savedScroll = sessionStorage.getItem("btechx_viewer_return_scroll");
      const savedElemId = sessionStorage.getItem("btechx_viewer_return_elem");

      if (savedScroll !== null) {
        const scrollPos = parseInt(savedScroll, 10);
        sessionStorage.removeItem("btechx_viewer_return_scroll");
        sessionStorage.removeItem("btechx_viewer_return_elem");

        if (isNaN(scrollPos) || scrollPos < 0) return;

        const performScroll = () => {
          if (savedElemId) {
            const el = document.getElementById(savedElemId);
            if (el) {
              el.scrollIntoView({ behavior: "smooth", block: "center" });
              return;
            }
          }
          window.scrollTo({ top: scrollPos, behavior: "smooth" });
        };

        requestAnimationFrame(() => setTimeout(performScroll, 50));
        setTimeout(performScroll, 220);
      }
    } catch (err) {}
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", restorePreviousScroll);
  } else {
    restorePreviousScroll();
  }
  window.addEventListener("pageshow", restorePreviousScroll);

  // 2. Central PDF Links Registry (Data/pdf-links.json) — Drive Links Only
  const externalPdfMap = new Map();
  const externalIdMap = new Map();
  const syllabusMetaMap = new Map();
  const isSubfolderInit =
    window.location.pathname.includes("/1stYearSub/") ||
    window.location.pathname.includes("/2ndYearSub/");
  const linksJsonUrl = `${isSubfolderInit ? "../" : ""}Data/pdf-links.json?_v=${Date.now()}`;

  const linksReadyPromise = fetch(linksJsonUrl)
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (!data || typeof data !== "object") return;
      const registerItem = (item) => {
        if (!item || !item.url) return;
        const cleanUrl = String(item.url).trim();
        if (!cleanUrl) return;
        if (item.id) {
          externalIdMap.set(String(item.id).trim(), cleanUrl);
        }
        if (item.local_path) {
          const cleanLocal = String(item.local_path)
            .replace(/^(\.\.\/)+/, "")
            .trim()
            .toLowerCase();
          if (cleanLocal) {
            externalPdfMap.set(cleanLocal, cleanUrl);
          }
        }
      };
      if (data.syllabus) {
        Object.values(data.syllabus).forEach((arr) => {
          if (Array.isArray(arr)) {
            arr.forEach((item) => {
              if (item && item.id) {
                syllabusMetaMap.set(String(item.id).trim(), {
                  url: String(item.url || "").trim(),
                  notesPage: String(item.notes_page || "").trim(),
                });
              }
              registerItem(item);
            });
          }
        });
      }
      if (data.subjects) {
        Object.values(data.subjects).forEach((yrObj) => {
          if (yrObj && typeof yrObj === "object") {
            Object.values(yrObj).forEach((arr) => {
              if (Array.isArray(arr)) arr.forEach(registerItem);
            });
          }
        });
      }
    })
    .catch(() => {});

  function getDocHexId(str) {
    if (window.BTechXUtils && typeof window.BTechXUtils.hexId === "function") {
      return window.BTechXUtils.hexId(str);
    }
    let h = 0x811c9dc5;
    const s = String(str || "").trim();
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h.toString(16).padStart(8, "0");
  }

  function isNormalPageNav(href) {
    return (
      href.endsWith(".html") ||
      href.includes(".html#") ||
      href.startsWith("#subjects") ||
      href.startsWith("#year-")
    );
  }

  function resolveDriveUrlForLink(link) {
    const cachedUrl = (link.getAttribute("data-drive-url") || "").trim();
    if (cachedUrl) return cachedUrl;
    const pdfId = (link.getAttribute("data-pdf-id") || "").trim();
    if (pdfId && externalIdMap.has(pdfId)) {
      return externalIdMap.get(pdfId);
    }
    const href = (link.getAttribute("href") || "").trim();
    if (
      !href ||
      href === "#" ||
      href.startsWith("javascript:") ||
      link.innerText.includes("Coming Soon")
    ) {
      return null;
    }
    if (href.startsWith("http://") || href.startsWith("https://")) {
      return href;
    }
    const normalized = href.replace(/^(\.\.\/)+/, "").trim().toLowerCase();
    return externalPdfMap.get(normalized) || null;
  }

  function markDisabled(link) {
    link.classList.add("disabled", "unavailable");
    link.setAttribute("aria-disabled", "true");
    link.setAttribute("tabindex", "-1");
    link.setAttribute("title", "PDF link not available yet (Unavailable)");
  }

  function markEnabled(link) {
    link.classList.remove("disabled", "unavailable");
    link.removeAttribute("aria-disabled");
    link.removeAttribute("tabindex");
    if (link.getAttribute("title") === "PDF link not available yet (Unavailable)") {
      link.removeAttribute("title");
    }
    if (link.innerText.toLowerCase().includes("coming soon")) {
      if (link.classList.contains("syl-link")) {
        link.innerHTML = '<i class="fas fa-download"></i> Download';
      } else if (link.classList.contains("qna-btn")) {
        link.innerHTML = '<i class="fas fa-question-circle"></i> QNA';
      } else {
        link.innerHTML = '<i class="fas fa-file-alt"></i> Download Notes';
      }
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const legacyModal = document.getElementById("pdfModal");
    if (legacyModal) legacyModal.remove();

    const pdfLinks = document.querySelectorAll(
      ".syl-link, .download-btn, .view-btn, .qna-btn",
    );

    // Initially lock non-nav links until pdf-links.json finishes loading
    pdfLinks.forEach((link) => {
      const href = (link.getAttribute("href") || "").trim();
      if (!isNormalPageNav(href)) {
        markDisabled(link);
      }
    });

    await linksReadyPromise;

    // Enable ONLY links that have a valid Drive/external URL in Data/pdf-links.json
    pdfLinks.forEach((link) => {
      const href = (link.getAttribute("href") || "").trim();
      if (isNormalPageNav(href)) return;
      const driveUrl = resolveDriveUrlForLink(link);
      if (driveUrl) {
        markEnabled(link);
      } else {
        markDisabled(link);
      }
    });

    // Auto-unblur Syllabus rows when a syllabus Drive URL or notes_page is added in Data/pdf-links.json
    document.querySelectorAll("tr").forEach((row) => {
      const sylLink = row.querySelector(".syl-link[data-pdf-id]");
      if (!sylLink) return;
      const pdfId = (sylLink.getAttribute("data-pdf-id") || "").trim();
      const meta = syllabusMetaMap.get(pdfId);
      if (!meta) return;

      const notesBtn = row.querySelector("a.btn-ghost");
      if (meta.notesPage && notesBtn) {
        notesBtn.setAttribute("href", meta.notesPage);
        notesBtn.classList.remove("disabled", "unavailable");
        notesBtn.removeAttribute("aria-disabled");
        notesBtn.removeAttribute("tabindex");
      }

      if (meta.url || meta.notesPage) {
        row.classList.remove("row-blurred");
      }
    });

    // Auto-unblur Home page subject cards when notes_page is added in Data/pdf-links.json
    document.querySelectorAll(".subject-card[data-syllabus-id]").forEach((card) => {
      const sid = (card.getAttribute("data-syllabus-id") || "").trim();
      const meta = syllabusMetaMap.get(sid);
      if (meta && meta.notesPage) {
        card.classList.remove("card-blurred");
        card.setAttribute("href", meta.notesPage);
        card.removeAttribute("aria-disabled");
        card.removeAttribute("tabindex");
      }
    });

    // Auto-unblur module/note blocks if any PDF link inside them is enabled
    document.querySelectorAll(".module-block.card-blurred, .note-card.card-blurred").forEach((block) => {
      const hasEnabledLink = Array.from(block.querySelectorAll(".download-btn, .view-btn, .qna-btn")).some(
        (btn) => !btn.classList.contains("disabled") && !btn.classList.contains("unavailable"),
      );
      if (hasEnabledLink) {
        block.classList.remove("card-blurred");
      }
    });

    function getLinkTitle(link) {
      let title = "Document Viewer";
      const subjectEl =
        link.closest("tr")?.querySelector(".syl-subject-name") ||
        link.closest(".module-block")?.querySelector("h3") ||
        link.closest(".note-card")?.querySelector("h3");
      if (subjectEl) {
        title = subjectEl.innerText.trim();
        if (
          link.classList.contains("qna-btn") ||
          link.innerText.includes("QNA")
        ) {
          title += " - Question Bank (QNA)";
        }
      }
      return title;
    }

    function applyViewerHref(link) {
      const href = (link.getAttribute("href") || "").trim();
      if (!href || isNormalPageNav(href) || href.startsWith("/v?")) return;
      const driveUrl = resolveDriveUrlForLink(link);
      if (!driveUrl) return;
      link.setAttribute("data-drive-url", driveUrl);
      const title = getLinkTitle(link);
      link.setAttribute(
        "href",
        `/v?file=${encodeURIComponent(driveUrl)}&title=${encodeURIComponent(title)}`,
      );
    }

    linksReadyPromise.then(() => {
      pdfLinks.forEach(applyViewerHref);
    });

    pdfLinks.forEach((link) => {
      link.addEventListener("contextmenu", () => applyViewerHref(link));
      link.addEventListener("auxclick", () => applyViewerHref(link));
      link.addEventListener("click", async (e) => {
        const href = (link.getAttribute("href") || "").trim();
        if (isNormalPageNav(href)) return;

        await linksReadyPromise;
        const driveUrl = resolveDriveUrlForLink(link);

        if (!driveUrl) {
          e.preventDefault();
          e.stopImmediatePropagation();
          return false;
        }

        e.preventDefault();

        const scrollY =
          window.pageYOffset ||
          document.documentElement.scrollTop ||
          window.scrollY ||
          0;
        const parentBlock = link.closest(
          ".module-block, tr, .note-card, .subject-card",
        );
        const elemId = parentBlock && parentBlock.id ? parentBlock.id : "";

        const title = getLinkTitle(link);

        const currentPath = window.location.pathname;
        const isSubfolder =
          currentPath.includes("/1stYearSub/") ||
          currentPath.includes("/2ndYearSub/");
        const viewerBase = isSubfolder ? "../viewer.html" : "viewer.html";
        const returnUrl = window.location.href;

        const hexId = getDocHexId(driveUrl);

        try {
          sessionStorage.setItem("btechx_viewer_return_url", returnUrl);
          sessionStorage.setItem("btechx_viewer_return_scroll", scrollY.toString());
          sessionStorage.setItem("btxLastInternalNav", Date.now().toString());
          sessionStorage.setItem(
            "btechx_doc_" + hexId,
            JSON.stringify({ url: driveUrl, title: title, ref: returnUrl }),
          );
          if (elemId) {
            sessionStorage.setItem("btechx_viewer_return_elem", elemId);
          } else {
            sessionStorage.removeItem("btechx_viewer_return_elem");
          }
        } catch (err) {}

        window.location.href = `${viewerBase}?id=${hexId}`;
      });
    });
  });
})();

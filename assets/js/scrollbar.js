// BTechX Custom In-Built Overlay Scrollbar (Zero Layout Shift)
(function initCustomOverlayScrollbar() {
  if (window.__btechxScrollbarInit) return;
  window.__btechxScrollbarInit = true;

  const styleId = "btechx-custom-scrollbar-style";
  if (!document.getElementById(styleId)) {
    const st = document.createElement("style");
    st.id = styleId;
    st.textContent = `
      html, body {
        scrollbar-width: none !important;
        -ms-overflow-style: none !important;
      }
      html::-webkit-scrollbar,
      body::-webkit-scrollbar {
        display: none !important;
        width: 0 !important;
        height: 0 !important;
      }
      .btechx-scrollbar-track {
        position: fixed;
        top: 8px;
        right: 4px;
        bottom: 8px;
        width: 8px;
        z-index: 9999;
        pointer-events: none;
        opacity: 0;
        transition: opacity 0.24s ease;
      }
      .btechx-scrollbar-track.is-visible {
        opacity: 1;
      }
      .btechx-scrollbar-thumb {
        position: absolute;
        top: 0;
        right: 0;
        width: 5px;
        min-height: 36px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.34);
        border: 1px solid rgba(0, 0, 0, 0.25);
        pointer-events: auto;
        cursor: grab;
        transition: width 0.16s ease, background 0.16s ease;
        will-change: transform, height;
      }
      .btechx-scrollbar-thumb:hover,
      .btechx-scrollbar-thumb.is-dragging {
        width: 7px;
        background: rgba(255, 255, 255, 0.72);
      }
      .btechx-scrollbar-thumb.is-dragging {
        cursor: grabbing;
      }
      @media (hover: none) and (pointer: coarse) {
        .btechx-scrollbar-track {
          width: 4px;
          right: 2px;
        }
        .btechx-scrollbar-thumb {
          width: 3px;
          pointer-events: none;
        }
      }
    `;
    document.head.appendChild(st);
  }

  function mount() {
    if (!document.body || document.getElementById("btechxScrollbar")) return;

    const track = document.createElement("div");
    track.id = "btechxScrollbar";
    track.className = "btechx-scrollbar-track";
    track.setAttribute("aria-hidden", "true");

    const thumb = document.createElement("div");
    thumb.id = "btechxScrollThumb";
    thumb.className = "btechx-scrollbar-thumb";
    track.appendChild(thumb);
    document.body.appendChild(track);

    let hideTimer = null;
    let isDragging = false;
    let dragStartY = 0;
    let dragStartScroll = 0;

    function getMetrics() {
      const docEl = document.documentElement;
      const scrollHeight = Math.max(docEl.scrollHeight, document.body.scrollHeight);
      const clientHeight = window.innerHeight || docEl.clientHeight;
      const maxScroll = Math.max(0, scrollHeight - clientHeight);
      const trackHeight = track.clientHeight || Math.max(100, clientHeight - 16);
      const thumbHeight =
        maxScroll <= 4
          ? 0
          : Math.max(36, Math.round((clientHeight / scrollHeight) * trackHeight));
      const maxThumbTop = Math.max(0, trackHeight - thumbHeight);
      return { scrollHeight, clientHeight, maxScroll, trackHeight, thumbHeight, maxThumbTop };
    }

    function showTemporarily() {
      const { maxScroll } = getMetrics();
      if (maxScroll <= 4) {
        track.classList.remove("is-visible");
        return;
      }
      track.classList.add("is-visible");
      if (hideTimer) clearTimeout(hideTimer);
      if (!isDragging) {
        hideTimer = setTimeout(() => {
          track.classList.remove("is-visible");
        }, 1100);
      }
    }

    function syncThumb() {
      const { maxScroll, thumbHeight, maxThumbTop } = getMetrics();
      if (maxScroll <= 4) {
        track.classList.remove("is-visible");
        return;
      }
      const scrollTop = window.scrollY || document.documentElement.scrollTop || 0;
      const ratio = Math.min(1, Math.max(0, scrollTop / maxScroll));
      const y = ratio * maxThumbTop;
      thumb.style.height = thumbHeight + "px";
      thumb.style.transform = `translateY(${y.toFixed(1)}px)`;
    }

    window.addEventListener(
      "scroll",
      () => {
        syncThumb();
        showTemporarily();
      },
      { passive: true },
    );

    window.addEventListener(
      "resize",
      () => {
        syncThumb();
      },
      { passive: true },
    );

    document.addEventListener(
      "mousemove",
      (e) => {
        if (isDragging) return;
        if (window.innerWidth - e.clientX <= 28) {
          syncThumb();
          showTemporarily();
        }
      },
      { passive: true },
    );

    thumb.addEventListener("mousedown", (e) => {
      e.preventDefault();
      isDragging = true;
      dragStartY = e.clientY;
      dragStartScroll = window.scrollY || document.documentElement.scrollTop || 0;
      thumb.classList.add("is-dragging");
      track.classList.add("is-visible");
      if (hideTimer) clearTimeout(hideTimer);
    });

    window.addEventListener("mousemove", (e) => {
      if (!isDragging) return;
      const { maxScroll, maxThumbTop } = getMetrics();
      if (maxThumbTop <= 0) return;
      const deltaY = e.clientY - dragStartY;
      const scrollDelta = (deltaY / maxThumbTop) * maxScroll;
      window.scrollTo(0, Math.min(maxScroll, Math.max(0, dragStartScroll + scrollDelta)));
    });

    window.addEventListener("mouseup", () => {
      if (!isDragging) return;
      isDragging = false;
      thumb.classList.remove("is-dragging");
      showTemporarily();
    });

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => syncThumb()).observe(document.body);
    }

    syncThumb();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();

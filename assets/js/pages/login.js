(function () {
  const $ = (id) => document.getElementById(id);
  let otpStep = false;
  const nextTarget = new URLSearchParams(window.location.search).get(
    "next",
  );

  const form = $("authForm"),
    msg = $("authMsg"),
    submitBtn = $("authSubmitBtn"),
    emailSendBtn = $("emailSendBtn"),
    googleBtn = $("googleLoginBtn"),
    authDivider = $("authDivider"),
    resendBtn = $("resendConfirmBtn"),
    emailInput = $("authEmail"),
    otpInput = $("authOtp"),
    otpGroup = $("otpStepGroup"),
    modal = $("googleTermsModal");

  function store(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key);
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch (e) {}
    return null;
  }

  /* Sample questions circular deck (6 subjects) */
  const PAPER_DECK = [
    {
      year: 1,
      subject: "Basic Electrical Engineering",
      unit: "Unit 1",
      questions: [
        "Define an electric circuit. Distinguish between an active element and a passive element, giving one example of each.",
        "Define voltage, current and power, and write the SI unit of each.",
        "State Ohm’s law and write the three forms of the power equation for a resistor.",
        "What is an ideal voltage source? Draw its V-I characteristic and state the value of its internal resistance.",
      ],
    },
    {
      year: 1,
      subject: "Engineering Physics",
      unit: "Unit 1",
      questions: [
        "State the conditions for sustained interference of light and derive the expression for fringe width in Young’s double-slit experiment.",
        "Distinguish between Fresnel and Fraunhofer diffraction with suitable examples.",
        "State Heisenberg’s uncertainty principle and apply it to show why electrons cannot exist inside the nucleus.",
        "Derive the time-independent Schrödinger wave equation for a particle in a one-dimensional potential box.",
      ],
    },
    {
      year: 1,
      subject: "Engineering Mathematics - I",
      unit: "Unit 1",
      questions: [
        "State Rolle’s theorem and verify it for f(x) = x² − 5x + 6 on the interval [2, 3].",
        "Expand f(x) = eˣ sin x in powers of x up to the term containing x⁴ using Maclaurin’s series.",
        "State Euler’s theorem on homogeneous functions and verify it for u = (x² + y²) / (x + y).",
        "Find the eigenvalues and corresponding eigenvectors of a 3×3 symmetric matrix.",
      ],
    },
    {
      year: 1,
      subject: "Universal Human Values (UHV)",
      unit: "Unit 1",
      questions: [
        "Define the value of an entity and illustrate it with one example.",
        "What should be the content and scope of value education?",
        "What are the two domains of education? State what each one addresses.",
        "Distinguish between 'what to do' and 'how to do' in the context of education.",
      ],
    },
    {
      year: 2,
      subject: "Database Engineering",
      unit: "Unit 1",
      questions: [
        "Define DBMS and list two key advantages over traditional file processing systems.",
        "Compare composite and multivalued attributes.",
        "Compare and contrast Generalization, Specialization, and Aggregation.",
        "A university stores student, examination and fee data in separate files. Discuss any five problems that may arise and explain how a DBMS can solve them.",
      ],
    },
    {
      year: 2,
      subject: "Computer Organization",
      unit: "Unit 1",
      questions: [
        "Explain the Von Neumann architecture with a neat block diagram showing the CPU, memory, and I/O units.",
        "Describe the phases of an instruction cycle with a flowchart.",
        "Explain Booth’s multiplication algorithm for signed binary numbers with an example.",
        "Compare direct, associative, and set-associative cache memory mapping techniques.",
      ],
    },
  ];
  const ORDINAL = { 1: "1st", 2: "2nd", 3: "3rd", 4: "4th" };

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  const deskEl = $("paperDesk");
  let activePaperIdx = 0;
  let flippingPaper = false;
  const paperCards = [];

  function buildPaperDeck() {
    if (!deskEl) return;
    deskEl.replaceChildren();
    paperCards.length = 0;

    PAPER_DECK.forEach((paper, idx) => {
      const card = el("div", "", "paper");
      card.dataset.index = String(idx);

      const body = el("div", "", "paper-body");
      const head = el("header");
      head.append(
        el("h2", paper.subject),
        el("p", "B.Tech, " + (ORDINAL[paper.year] || "1st") + " year practice questions"),
      );

      const meta = el("div", "", "paper-meta");
      meta.append(
        el("span", paper.unit),
        el("span", "Short and long answer"),
      );

      const list = el("ol");
      paper.questions.forEach((q) => list.append(el("li", q)));

      body.append(
        head,
        meta,
        list,
        el("p", "Click paper to flip · Sign in for full model papers.", "paper-note"),
      );
      card.append(body);
      deskEl.append(card);
      paperCards.push(card);
    });
  }

  function syncDeckPositions() {
    const total = paperCards.length;
    paperCards.forEach((card, idx) => {
      const pos = (idx - activePaperIdx + total) % total;
      card.dataset.pos = String(pos);
    });
  }

  function cyclePaperDeck() {
    if (flippingPaper || paperCards.length < 2) return;
    flippingPaper = true;
    const leavingCard = paperCards[activePaperIdx];
    leavingCard.classList.add("is-leaving");
    activePaperIdx = (activePaperIdx + 1) % paperCards.length;
    syncDeckPositions();
    setTimeout(() => {
      leavingCard.classList.remove("is-leaving");
      flippingPaper = false;
    }, 300);
  }

  function renderPaper(year) {
    const matchIdx = PAPER_DECK.findIndex((p) => p.year === Number(year));
    activePaperIdx = matchIdx >= 0 ? matchIdx : 0;
    syncDeckPositions();
  }

  buildPaperDeck();
  if (deskEl) {
    deskEl.addEventListener("click", cyclePaperDeck);
    deskEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        cyclePaperDeck();
      }
    });
  }

  const savedYear = parseInt(store("selectedAcademicYear"), 10);
  const startYear = savedYear >= 1 && savedYear <= 4 ? savedYear : 1;
  renderPaper(startYear);

  function showMessage(type, text) {
    msg.className = "msg " + type;
    msg.textContent = text;
  }

  function setBusy(button, busy, label) {
    button.disabled = busy;
    button.setAttribute("aria-busy", String(busy));
    if (label) button.textContent = label;
  }

  const idleLabel = () => (otpStep ? "Verify & Sign in" : "");

  function setError(input, errId, text) {
    $(errId).textContent = text;
    input.setAttribute("aria-invalid", String(Boolean(text)));
  }

  function clearErrors() {
    [
      [emailInput, "emailErr"],
      [otpInput, "otpErr"],
    ].forEach(([input, id]) => setError(input, id, ""));
  }

  function validate() {
    clearErrors();
    const emailErr = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(
      emailInput.value.trim(),
    )
      ? ""
      : "Enter a valid email, like you@example.com.";
    setError(emailInput, "emailErr", emailErr);
    if (emailErr) {
      emailInput.focus();
      return false;
    }
    if (otpStep) {
      const codeVal = otpInput.value.trim();
      const otpErr =
        codeVal.length < 6
          ? "Enter the 6-digit verification code sent to your email."
          : "";
      setError(otpInput, "otpErr", otpErr);
      otpBoxes.forEach((b) =>
        b.setAttribute("aria-invalid", otpErr ? "true" : "false"),
      );
      if (otpErr) {
        const firstEmpty = otpBoxes.find((b) => !b.value) || otpBoxes[0];
        if (firstEmpty) firstEmpty.focus();
        return false;
      }
    }
    return true;
  }

  const otpStage = $("otpStage");
  const otpRow = $("otpBoxes");
  const otpCells = Array.from(document.querySelectorAll("#otpBoxes .otp-cell"));
  const otpBoxes = Array.from(document.querySelectorAll("#otpBoxes .otp-input"));
  const armLeft = $("arm-left");
  const armRight = $("arm-right");
  const leftLen = (armLeft && typeof armLeft.getTotalLength === "function" ? armLeft.getTotalLength() : 0) || 42.43;
  const rightLen = (armRight && typeof armRight.getTotalLength === "function" ? armRight.getTotalLength() : 0) || 84.85;
  let otpAnimState = "idle";
  let otpTimers = [];

  function scheduleOtp(fn, ms) {
    const id = setTimeout(() => {
      otpTimers = otpTimers.filter((t) => t !== id);
      fn();
    }, ms);
    otpTimers.push(id);
    return id;
  }

  function clearOtpTimers() {
    while (otpTimers.length) clearTimeout(otpTimers.pop());
  }

  function resetTickPaths() {
    if (!armLeft || !armRight) return;
    armLeft.style.strokeDasharray = `${leftLen.toFixed(2)}`;
    armLeft.style.strokeDashoffset = `${leftLen.toFixed(2)}`;
    armRight.style.strokeDasharray = `${rightLen.toFixed(2)}`;
    armRight.style.strokeDashoffset = `${rightLen.toFixed(2)}`;
  }
  resetTickPaths();

  function syncFilledClasses() {
    otpBoxes.forEach((b) => b.classList.toggle("has-value", b.value.length === 1));
  }

  function popOtpBox(idx) {
    const el = otpBoxes[idx];
    if (!el) return;
    el.classList.remove("is-pop", "is-clear");
    void el.offsetWidth;
    el.classList.add("is-pop");
  }

  function computeConvergeTargets() {
    if (!otpStage) return;
    const stageRect = otpStage.getBoundingClientRect();
    const centerX = stageRect.left + stageRect.width * 0.5;
    const centerY = stageRect.top + stageRect.height * 0.5;
    otpCells.forEach((cell) => {
      const r = cell.getBoundingClientRect();
      const cx = r.left + r.width * 0.5;
      const cy = r.top + r.height * 0.5;
      const sy = 0.24 * (r.width / Math.max(1, r.height));
      cell.style.setProperty("--tx", `${(centerX - cx).toFixed(2)}px`);
      cell.style.setProperty("--ty", `${(centerY - cy).toFixed(2)}px`);
      cell.style.setProperty("--sy", sy.toFixed(3));
    });
  }

  function setOtpStageState(next) {
    otpAnimState = next;
    if (!otpStage) return;
    otpStage.dataset.state = next;
    if (next === "idle") {
      if (otpRow) otpRow.classList.remove("is-shaking");
      resetTickPaths();
      otpBoxes.forEach((b) => { b.disabled = false; });
      syncFilledClasses();
    } else if (next === "verifying") {
      if (otpRow) otpRow.classList.remove("is-shaking");
      otpBoxes.forEach((b) => { b.disabled = true; });
    } else if (next === "converging") {
      computeConvergeTargets();
      resetTickPaths();
      void otpStage.offsetWidth;
      otpBoxes.forEach((b) => { b.disabled = true; });
    } else if (next === "blooming" || next === "success") {
      otpBoxes.forEach((b) => { b.disabled = true; });
    } else if (next === "error") {
      otpBoxes.forEach((b) => { b.disabled = false; });
      if (otpRow) {
        otpRow.classList.remove("is-shaking");
        void otpRow.offsetWidth;
        otpRow.classList.add("is-shaking");
      }
    }
  }

  function resetOtpImmediate(focusFirst = true) {
    clearOtpTimers();
    otpBoxes.forEach((b) => {
      b.value = "";
      b.disabled = false;
      b.setAttribute("aria-invalid", "false");
      b.classList.remove("has-value", "is-pop", "is-clear");
    });
    otpInput.value = "";
    setOtpStageState("idle");
    if (focusFirst && otpBoxes[0]) otpBoxes[0].focus();
  }

  function clearOtpWave(focusFirst = true) {
    clearOtpTimers();
    for (let i = otpBoxes.length - 1; i >= 0; i--) {
      const idx = i;
      scheduleOtp(() => {
        const el = otpBoxes[idx];
        if (!el) return;
        el.classList.remove("is-pop");
        el.classList.add("is-clear");
        scheduleOtp(() => {
          el.value = "";
          el.classList.remove("is-clear", "has-value");
          el.setAttribute("aria-invalid", "false");
          if (idx === 0) {
            otpInput.value = "";
            setOtpStageState("idle");
            if (focusFirst && otpBoxes[0]) otpBoxes[0].focus();
          }
        }, 180);
      }, (otpBoxes.length - 1 - idx) * 55);
    }
  }

  function syncOtpValue() {
    otpInput.value = otpBoxes.map((b) => b.value).join("");
    setError(otpInput, "otpErr", "");
    otpBoxes.forEach((b) => b.setAttribute("aria-invalid", "false"));
    syncFilledClasses();
  }

  function fillOtpAnimated(rawDigits, startIdx = 0) {
    const clean = String(rawDigits || "").replace(/\D/g, "").slice(0, otpBoxes.length - startIdx);
    if (!clean.length) return;
    if (otpAnimState === "error") resetOtpImmediate(false);
    clearOtpTimers();
    for (let k = 0; k < clean.length; k++) {
      const targetIdx = startIdx + k;
      const d = clean[k];
      scheduleOtp(() => {
        if (!otpBoxes[targetIdx]) return;
        otpBoxes[targetIdx].value = d;
        popOtpBox(targetIdx);
        syncOtpValue();
        const nextEl = otpBoxes[Math.min(otpBoxes.length - 1, targetIdx + 1)];
        if (nextEl) nextEl.focus();
        if (k === clean.length - 1 && otpInput.value.length === otpBoxes.length && otpStep && !submitBtn.disabled) {
          scheduleOtp(() => form.requestSubmit(), 260);
        }
      }, k * 75);
    }
  }

  otpBoxes.forEach((box, idx) => {
    box.addEventListener("input", () => {
      if (otpAnimState !== "idle" && otpAnimState !== "error") {
        box.value = "";
        return;
      }
      const digits = (box.value || "").replace(/\D/g, "");
      if (!digits) {
        box.value = "";
        syncOtpValue();
        return;
      }
      if (digits.length > 1) {
        box.value = "";
        fillOtpAnimated(digits, digits.length >= otpBoxes.length ? 0 : idx);
        return;
      }
      if (otpAnimState === "error") setOtpStageState("idle");
      box.value = digits;
      popOtpBox(idx);
      syncOtpValue();
      if (idx < otpBoxes.length - 1) {
        otpBoxes[idx + 1].focus();
      } else if (otpInput.value.length === otpBoxes.length && otpStep && !submitBtn.disabled) {
        scheduleOtp(() => form.requestSubmit(), 260);
      }
    });
    box.addEventListener("keydown", (e) => {
      if (otpAnimState !== "idle" && otpAnimState !== "error") {
        e.preventDefault();
        return;
      }
      if (e.key === "Backspace" && !box.value && idx > 0) {
        otpBoxes[idx - 1].value = "";
        otpBoxes[idx - 1].focus();
        syncOtpValue();
      } else if (e.key === "ArrowLeft" && idx > 0) {
        e.preventDefault();
        otpBoxes[idx - 1].focus();
      } else if (e.key === "ArrowRight" && idx < otpBoxes.length - 1) {
        e.preventDefault();
        otpBoxes[idx + 1].focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        otpBoxes[0].focus();
      } else if (e.key === "End") {
        e.preventDefault();
        otpBoxes[otpBoxes.length - 1].focus();
      }
    });
    box.addEventListener("paste", (e) => {
      e.preventDefault();
      if (otpAnimState !== "idle" && otpAnimState !== "error") return;
      const pasted = ((e.clipboardData || window.clipboardData).getData("text") || "").replace(/\D/g, "");
      if (!pasted) return;
      fillOtpAnimated(pasted, pasted.length >= otpBoxes.length ? 0 : idx);
    });
    box.addEventListener("focus", () => {
      if (otpAnimState === "idle" || otpAnimState === "error") box.select();
    });
  });

  window.addEventListener("resize", () => {
    if (otpAnimState === "converging" || otpAnimState === "blooming" || otpAnimState === "success") {
      computeConvergeTargets();
    }
  });

  emailInput.addEventListener("input", () => setError(emailInput, "emailErr", ""));

  let resendTimer = null;
  let resendCooldownUntil = 0;

  function stopResendCooldown() {
    if (resendTimer) {
      clearInterval(resendTimer);
      resendTimer = null;
    }
    resendCooldownUntil = 0;
    resendBtn.disabled = false;
    resendBtn.textContent = "Resend OTP";
  }

  function startResendCooldown(seconds) {
    const secs = Math.max(1, Number(seconds) || 60);
    resendCooldownUntil = Date.now() + secs * 1000;
    try {
      sessionStorage.setItem("btechx_otp_cooldown_until", String(resendCooldownUntil));
    } catch (e) {}
    if (resendTimer) clearInterval(resendTimer);
    const tick = () => {
      const rem = Math.ceil((resendCooldownUntil - Date.now()) / 1000);
      if (rem <= 0) {
        stopResendCooldown();
        try { sessionStorage.removeItem("btechx_otp_cooldown_until"); } catch (e) {}
        return;
      }
      resendBtn.disabled = true;
      resendBtn.textContent = `Resend OTP in ${rem}s`;
    };
    tick();
    resendTimer = setInterval(tick, 1000);
  }

  function setOtpStep(active) {
    otpStep = active;
    if (googleBtn) googleBtn.hidden = active;
    if (authDivider) authDivider.hidden = active;
    if (emailSendBtn) emailSendBtn.hidden = active;
    otpGroup.hidden = !active;
    emailInput.readOnly = active;
    submitBtn.hidden = !active;
    submitBtn.textContent = idleLabel();
    resendBtn.hidden = !active;
    if (active) {
      resetOtpImmediate(true);
    } else {
      stopResendCooldown();
      resetOtpImmediate(false);
      emailInput.focus();
    }
  }

  $("changeEmailBtn").addEventListener("click", () => {
    setOtpStep(false);
    clearErrors();
    showMessage("", "");
  });

  function getRedirectDestination() {
    const isSafeRel = (v) =>
      v &&
      !v.startsWith("/") &&
      !v.includes("//") &&
      !v.includes("\\") &&
      /^[a-zA-Z0-9_.\-/?=&#]+$/.test(v);

    let candidate = nextTarget;
    if (!candidate && document.referrer) {
      try {
        const refUrl = new URL(document.referrer);
        if (refUrl.origin === window.location.origin) {
          candidate =
            refUrl.pathname.replace(/^\/+/, "") +
            refUrl.search +
            refUrl.hash;
        }
      } catch (e) {}
    }
    if (candidate) {
      const cleanPath = candidate.split(/[?#]/)[0].toLowerCase();
      if (
        cleanPath === "welcome.html" ||
        cleanPath === "login.html" ||
        cleanPath === ""
      ) {
        return "index.html";
      }
      if (isSafeRel(candidate)) return candidate;
    }
    return "index.html";
  }

  const PROTECTED_PAGE_RE =
    /(paper|articles|xchat|settings|profile|video-viewer)\.html/i;
  const returnDest = getRedirectDestination();
  const safePublicDest = PROTECTED_PAGE_RE.test(returnDest)
    ? "index.html"
    : returnDest;
  const backLinkEl = $("backLink");
  if (backLinkEl) backLinkEl.href = safePublicDest;

  if (nextTarget && PROTECTED_PAGE_RE.test(nextTarget)) {
    $("authNotice").textContent =
      "Sign in to open that page. Model papers and articles need an account.";
    $("authNotice").hidden = false;
  }

  async function api(url, options, fallback) {
    try {
      return await window.BTechXApi.request(url, options, fallback);
    } catch (err) {
      const detail = err && err.message ? err.message : "";
      if (/invalid login credentials/i.test(detail)) {
        throw new Error("Email or password is incorrect.");
      }
      throw err;
    }
  }

  const postJSON = (body) => ({
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  function saveSession(data, fallbackToken) {
    store("btechx_guest", null);
    store("btechx_onboarded", "1");
    const cap = window.Capacitor && window.Capacitor.Plugins;
    const isNativeCap = Boolean(cap && cap.Browser && cap.App);
    store(
      "btechx_access_token",
      isNativeCap ? data.access_token || fallbackToken || "cookie" : "cookie",
    );
    store("btechx_user", JSON.stringify(data.user || {}));
    if (data.user && data.user.year)
      store("selectedAcademicYear", String(data.user.year));
  }

  async function signOut() {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    store("btechx_access_token", null);
    store("btechx_user", null);
  }

  function showProfile(user) {
    $("authHeading").textContent = "You’re signed in";
    if ($("authSubtitle")) $("authSubtitle").textContent = "This is the account on this device.";
    $("authFormSection").hidden = true;
    $("authNotice").hidden = true;
    const year = parseInt(user.year, 10) || 1;
    $("authProfileMeta").replaceChildren(
      ...[
        ["Name", user.name || "Student"],
        ["Email", user.email || ""],
        ["Year", ORDINAL[year] || String(year)],
      ].map(([k, v]) => {
        const row = el("div");
        row.append(el("dt", k), el("dd", v));
        return row;
      }),
    );
    $("authContinue").href = getRedirectDestination();
    $("authProfileBox").hidden = false;
    if (ORDINAL[year]) renderPaper(year);
  }

  function completeWithTermsCheck(data, fallbackToken) {
    const uid = (data.user && data.user.id) || "";
    const key = uid
      ? `btechx_terms_accepted_${uid}`
      : "btechx_terms_accepted";
    const finish = () => {
      store(key, "1");
      saveSession(data, fallbackToken);
      window.location.replace(getRedirectDestination());
    };
    if (data.terms_accepted) return finish();

    const decline = async () => {
      modal.close();
      await signOut();
      showMessage("error", "Accept the Terms & Conditions to sign in.");
    };
    $("googleTermsAgreeBtn").onclick = async () => {
      const agreeBtn = $("googleTermsAgreeBtn");
      agreeBtn.disabled = true;
      try {
        const headers = {};
        const bearer =
          fallbackToken && fallbackToken !== "cookie"
            ? fallbackToken
            : data.access_token;
        if (bearer && bearer !== "cookie") {
          headers["Authorization"] = `Bearer ${bearer}`;
        }
        const res = await fetch("/api/auth/accept-terms", {
          method: "POST",
          credentials: "same-origin",
          headers,
        });
        const resData = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(
            resData.detail ||
              "Could not save Terms acceptance. Please try again.",
          );
        }
        if (resData.user) {
          data.user = resData.user;
        } else if (data.user) {
          data.user.terms_accepted = true;
        }
        if (resData.access_token) {
          data.access_token = resData.access_token;
        }
        agreeBtn.disabled = false;
        modal.close();
        finish();
      } catch (e) {
        agreeBtn.disabled = false;
        modal.close();
        showMessage(
          "error",
          (e && e.message) ||
            "Could not save Terms acceptance. Please try again.",
        );
      }
    };
    $("googleTermsCancelBtn").onclick = decline;
    modal.oncancel = (e) => {
      e.preventDefault();
      decline();
    };
    modal.showModal();
  }

  /* Direct Google OAuth (?google_done=1) OR legacy hash callback (#access_token=...) */
  function handleOAuthCallback() {
    const searchParams = new URLSearchParams(window.location.search);
    if (searchParams.get("google_error") === "1") {
      searchParams.delete("google_error");
      const cleanQ = searchParams.toString();
      history.replaceState(
        null,
        "",
        window.location.pathname + (cleanQ ? `?${cleanQ}` : ""),
      );
      showMessage(
        "error",
        "Google sign in was cancelled or failed. Please try again.",
      );
      return false;
    }

    if (searchParams.get("google_done") === "1") {
      searchParams.delete("google_done");
      const cleanQ = searchParams.toString();
      history.replaceState(
        null,
        "",
        window.location.pathname + (cleanQ ? `?${cleanQ}` : ""),
      );
      showMessage("success", "Finishing Google sign in…");
      api("/api/auth/me", undefined, "Google sign in failed. Try again.")
        .then((data) =>
          completeWithTermsCheck(
            {
              user: data.user,
              access_token: data.access_token || "",
              terms_accepted: Boolean(
                data.user && data.user.terms_accepted,
              ),
            },
            data.access_token || "",
          ),
        )
        .catch((err) => showMessage("error", err.message));
      return true;
    }

    const hash = new URLSearchParams(window.location.hash.slice(1));
    const accessToken = hash.get("access_token");
    if (!accessToken) return false;
    history.replaceState(
      null,
      "",
      window.location.pathname + window.location.search,
    );
    showMessage("success", "Finishing Google sign in…");

    api(
      "/api/auth/oauth-session",
      postJSON({
        access_token: accessToken,
        refresh_token: hash.get("refresh_token") || "",
      }),
      "Google sign in failed. Try again.",
    )
      .then((data) => completeWithTermsCheck(data, accessToken))
      .catch((err) => showMessage("error", err.message));
    return true;
  }

  const searchParams = new URLSearchParams(window.location.search);
  if (searchParams.get("logged_out") === "1") {
    store("btechx_access_token", null);
    store("btechx_user", null);
    try {
      sessionStorage.removeItem("btechx_cookie_synced");
      sessionStorage.removeItem("btechx_me_ts");
    } catch (e) {}
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    searchParams.delete("logged_out");
    const cleanOutQ = searchParams.toString();
    history.replaceState(null, "", window.location.pathname + (cleanOutQ ? `?${cleanOutQ}` : ""));
  } else if (!handleOAuthCallback()) {
    const token = store("btechx_access_token");
    if (token || store("btechx_user")) {
      fetch(
        "/api/auth/me",
        token
          ? { headers: { Authorization: `Bearer ${token}` } }
          : undefined,
      )
        .then((r) => {
          if (r.status === 401) {
            store("btechx_access_token", null);
            store("btechx_user", null);
            return null;
          }
          return r.ok ? r.json() : null;
        })
        .then((data) => {
          if (data && data.user) {
            if (data.terms_accepted || data.user.terms_accepted) {
              saveSession(data, data.access_token || "cookie");
              window.location.replace(nextTarget ? getRedirectDestination() : "index.html");
            } else {
              completeWithTermsCheck(data, data.access_token || "cookie");
            }
          }
        })
        .catch(() => {});
    }
  }

  const capPlugins = window.Capacitor && window.Capacitor.Plugins;
  const isCapApp = Boolean(capPlugins && capPlugins.Browser && capPlugins.App);

  async function completeAppSession(appToken) {
    if (!appToken) return;
    try {
      const data = await api(
        `/api/auth/app-session?token=${encodeURIComponent(appToken)}`,
        undefined,
        "Could not complete Google sign in.",
      );
      if (data && data.user) {
        saveSession(data, data.access_token || appToken);
        showProfile(data.user);
      }
    } catch (err) {
      showMessage("error", err.message);
    } finally {
      googleBtn.disabled = false;
      googleBtn.removeAttribute("aria-busy");
    }
  }

  if (isCapApp) {
    capPlugins.App.addListener("appUrlOpen", ({ url }) => {
      if (!url || !url.startsWith("btechx://auth")) return;
      try { capPlugins.Browser.close().catch(() => {}); } catch (e) {}
      try {
        const parsed = new URL(url);
        const tok = parsed.searchParams.get("token");
        if (tok) completeAppSession(tok);
      } catch (e) {}
    });
    if (typeof capPlugins.Browser.addListener === "function") {
      capPlugins.Browser.addListener("browserFinished", () => {
        googleBtn.disabled = false;
        googleBtn.removeAttribute("aria-busy");
      });
    }
  }

  const appTokenParam = new URLSearchParams(window.location.search).get("app_token");
  if (appTokenParam) {
    completeAppSession(appTokenParam);
  }

  googleBtn.addEventListener("click", async () => {
    googleBtn.disabled = true;
    googleBtn.setAttribute("aria-busy", "true");
    try {
      const effectiveNext = getRedirectDestination();
      const qs = new URLSearchParams();
      if (effectiveNext && effectiveNext !== "index.html") qs.set("next", effectiveNext);
      if (isCapApp) qs.set("app", "1");
      const q = qs.toString() ? `?${qs.toString()}` : "";
      const data = await api(
        `/api/auth/google${q}`,
        undefined,
        "Google sign in is unavailable. Use your email instead.",
      );
      if (!data.url)
        throw new Error(
          "Google sign in is unavailable. Use your email instead.",
        );
      if (isCapApp) {
        await capPlugins.Browser.open({ url: data.url });
        return;
      }
      window.location.href = data.url;
    } catch (err) {
      showMessage("error", err.message);
      googleBtn.disabled = false;
      googleBtn.removeAttribute("aria-busy");
    }
  });

  /* Re-enable buttons if the browser restores this page with Back */
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    googleBtn.disabled = false;
    googleBtn.removeAttribute("aria-busy");
    if (emailSendBtn) setBusy(emailSendBtn, false);
    setBusy(submitBtn, false, idleLabel());
  });

  $("authGuestBtn").addEventListener("click", async () => {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    store("btechx_access_token", null);
    store("btechx_user", null);
    try {
      sessionStorage.removeItem("btechx_cookie_synced");
      sessionStorage.removeItem("btechx_me_ts");
    } catch (e) {}
    store("btechx_onboarded", "1");
    store("btechx_guest", "1");
    window.location.replace(safePublicDest);
  });

  const maskEmail = (raw) => {
    const clean = String(raw || "").trim();
    const atIdx = clean.indexOf("@");
    if (atIdx <= 0) return clean;
    const local = clean.slice(0, atIdx);
    const domain = clean.slice(atIdx);
    if (local.length === 1) return `${local}****${domain}`;
    return `${local[0]}****${local[local.length - 1]}${domain}`;
  };

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const activeSubmitBtn = otpStep ? submitBtn : (emailSendBtn || submitBtn);
    if (activeSubmitBtn.disabled || !validate()) return;
    const email = emailInput.value.trim();

    showMessage("", "");
    if (!otpStep) {
      setBusy(activeSubmitBtn, true);
      try {
        const data = await api(
          "/api/auth/otp/send",
          postJSON({ email }),
          "Could not send OTP. Try again.",
        );
        setBusy(activeSubmitBtn, false);
        setOtpStep(true);
        startResendCooldown(data.retry_after || 60);
        showMessage("success", `The OTP is sent to your email ${maskEmail(email)}`);
      } catch (err) {
        showMessage("error", err.message);
        setBusy(activeSubmitBtn, false);
      }
      return;
    }

    setBusy(submitBtn, true, "Verifying…");
    setOtpStageState("verifying");
    const minSweep = new Promise((res) => setTimeout(res, 700));
    try {
      const [data] = await Promise.all([
        api(
          "/api/auth/otp/verify",
          postJSON({
            email,
            token: otpInput.value.trim(),
            year: startYear,
          }),
          "Invalid or expired OTP.",
        ),
        minSweep,
      ]);
      setOtpStageState("converging");
      await new Promise((res) => scheduleOtp(() => {
        setOtpStageState("blooming");
        scheduleOtp(() => {
          setOtpStageState("success");
          res();
        }, 1250);
      }, 1050));
      setBusy(submitBtn, false, idleLabel());
      completeWithTermsCheck(data, data.access_token || "");
    } catch (err) {
      showMessage("error", err.message);
      setBusy(submitBtn, false, idleLabel());
      setOtpStageState("error");
      scheduleOtp(() => {
        if (otpAnimState === "error") clearOtpWave(true);
      }, 1150);
    }
  });

  resendBtn.addEventListener("click", async () => {
    if (Date.now() < resendCooldownUntil) return;
    const email = emailInput.value.trim();
    if (!email) return emailInput.focus();
    resendBtn.disabled = true;
    resendBtn.textContent = "Sending…";
    try {
      const data = await api(
        "/api/auth/otp/send",
        postJSON({ email }),
        "Couldn’t resend the OTP. Try again.",
      );
      startResendCooldown(data.retry_after || 60);
      showMessage("success", `The OTP is sent to your email ${maskEmail(email)}`);
    } catch (err) {
      showMessage("error", err.message);
      const match = String(err.message || "").match(/(\d+)s/);
      if (match) {
        startResendCooldown(Number(match[1]));
      } else {
        resendBtn.disabled = false;
        resendBtn.textContent = "Resend OTP";
      }
    }
  });

  $("authLogoutBtn").addEventListener("click", async () => {
    await signOut();
    window.location.reload();
  });
})();

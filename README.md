# BTechX 🚀

> **A Free, Modern Academic Resource & AI Tools Platform for B.Tech Engineering Students.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE-MIT)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE-APACHE)
[![Website](https://img.shields.io/badge/Website-btechx.online-blue.svg)](https://btechx.online)
[![Build Status](https://img.shields.io/badge/Branch-main-success.svg)](https://github.com/devakalpyrate/yourclg/tree/main)
[![Tech Stack](https://img.shields.io/badge/Stack-FastAPI%20%7C%20Supabase%20%7C%20HTML5%20%7C%20CSS3%20%7C%20JS-informational.svg)](#tech-stack)

---

## 📌 Overview

**BTechX** is a state-of-the-art, open-source web application designed to simplify learning for undergraduate B.Tech engineering students. It provides instant access to organized branch-wise notes, syllabus documents, unit-wise reference PDFs, and custom developer/AI tools—all wrapped in a sleek, ultra-smooth monochrome dark interface.

🌐 **Live Website (`main`)**: [btechx.online](https://btechx.online)

---

## 🚀 Full-Stack Architecture & Highlights

- **⚡ Python FastAPI Full-Stack Backend (`backend/`, `api/index.py`, `vercel.json`)**:
  - Serverless-ready FastAPI backend deployed on **Vercel** (`@vercel/python`), serving protected pages, auth APIs, and the server-side Model Paper Engine.
  - `/tmp` fallback support for read-only serverless filesystems and `.vercelignore` filtering to exclude heavy local PDFs/office files while bundling `Data/Questions/*.csv` and diagram assets.
- **🔐 Auth, Transactional Email OTP & Cross-Tab Sync (`pages/login.html`, `backend/auth.py`, `backend/email_service.py`, `assets/js/nav.js`)**:
  - **Google OAuth + 6-Digit Email OTP**: Transactional email OTP via Resend / SendGrid / Gmail SMTP (with dev-only console mock gated by `ALLOW_DEV_OTP`, fail-closed in production), HMAC-SHA256 hashed OTP challenges (`public.otp_challenges`), and interactive point-to-tick OTP + mobile Lotus bloom UI.
  - **Cross-Tab Auto-Refresh & Session Isolation**: Logging out or switching accounts in one tab automatically syncs and reloads other open tabs on return; strictly isolated per-user sessions, theme preferences, and study year state.
  - **Security Hardening**: Rate limiting, XSS escaping (`</script>` breakout protection), prompt-injection & cross-user query guards in `backend/xchat.py`, security headers, and `403` protection on `.env`, `backend/`, and raw `Data/Questions/*.csv`.
- **⚙️ Profile, Theme Persistence & Public Academic Cards (`pages/profile.html`, `/u/<id>`)**:
  - Unified responsive dashboard for **Account**, **Appearance & Theme** (Invert Light Mode + Minimal Distraction-Free Mode synced to encrypted DB prefs), **XChat Details** (Google Drive `appDataFolder` auto-backup), and **Delete Account**.
  - **Private-by-Default Public Academic Profile (`/u/<id>`)**: Opt-in `is_public` toggle sharing only Name (with numeric masking), College, Course, Branch, and Year (email & phone always private), SSR `Person` JSON-LD metadata, and live visibility sync.
  - **7-Day Encrypted Retention & Quota Guard (`public.deleted_users`, `public.email_quota_guard`)**: Deleted accounts are AES-256-GCM encrypted and auto-purged after 7 days; re-login starts fresh while `email_quota_guard` prevents XChat/YouTube quota resets across delete/re-login cycles.
- **📄 Central Drive PDF Registry & Auto-Unblur (`Data/pdf-links.json`, `assets/js/pdf-modal.js`)**:
  - Single JSON registry managing all Syllabus and Subject PDFs; Syllabus rows and blurred Home page subject cards automatically unlock and become clickable as soon as their Drive `url` or `notes_page` is added.
- **📱 Mobile & UI Refinement**:
  - Custom zero-layout-shift overlay scrollbar across pages, mobile-polished drawer & Settings controls, and streamlined subject pages.

---

## ✨ Key Features

- **📚 Organized B.Tech Curriculum**:
  - **1st Year Subjects**: Engineering Mathematics 1 & 2, Engineering Physics, Basic Electrical Engineering (BEE), Computer Science & Programming (CSE), Basic Electronics (IEE), Basic Mechanical Engineering (IME).
  - **2nd Year Subjects**: Discrete Mathematical Structures (DMGT), Database Engineering (DBE), Data Communication & Computer Networks (DCCN), Environmental Science (BEVS), Universal Human Values (UHV), and Engineering Chemistry.
- **🤖 XChat AI Tutor (`pages/xchat.html`, `backend/xchat.py`, `backend/drive_sync.py`)**:
  - Desktop-exclusive RAG study assistant backed by Pinecone vector DB indexed with CGU syllabus & PYQs, KaTeX/LaTeX math & table rendering, streaming responses, and user memory summary.
  - **40-Credit System**: Starts a 3-hour reset countdown only when 10% (4 credits) or fewer remain.
  - **Zero-Cost Google Drive Backup**: Stores and syncs chat threads, deletions, and memory directly in each user's private Google Drive `appDataFolder`.
- **📰 Articles & Resources (`pages/articles.html`, `assets/js/articles-data.js`)**:
  - 4-tab layout (**Featured**, **Interactive Websites**, **Videos**, **Research Paper**) with a sliding pill indicator (responsive `2×2` grid on mobile), dot-matrix skeleton loaders, duration timestamps, randomized Google Sheet video library, and Coming Soon placeholder for open-access Research Papers.
- **🎬 YouTube-Style Video Viewer (`video-viewer.html`)**:
  - Single-page watch experience (`video-viewer.html?v=<id>`) with an unscrollable full-viewport desktop theater layout and a mobile YouTube-style sticky player + feed layout.
  - Smooth constant-speed (`linear`) dark shimmer skeleton loader while the embedded player initializes, plus `file://` preview fallback and dynamic recommendation sidebar.
- **📝 Model Paper Generator (`paper.html`)**:
  - Generates 5 distinct randomized exam paper sets (`Mid-Sem` & `End-Sem`) from CSV question banks with embedded fallback support, KaTeX math rendering, `html2pdf` PDF export, and a 3-minute heartbeat `localStorage` cache.
- **⚡ Ultra-Smooth & Fluid Performance**:
  - Hardware-accelerated GPU transitions (`will-change`, 3D transforms).
  - High-end `cubic-bezier` easing curves for responsive hover states.
  - Zero 300ms tap-delay (`touch-action: manipulation`) and transparent touch highlights tailored for mobile users.
- **📄 Native PDF Modal Viewer**:
  - **Desktop**: In-page glassmorphic preview modal with 404 fallback handling.
  - **Mobile & Tablet**: Direct native browser tab redirection for optimal readability.
- **🛠️ AI Tools Suite**:
  - **Metacleaner**: Instant privacy tool to clean EXIF and metadata from shared files.
  - **Angkor AI**: Video lecture analyzer that converts educational videos into structured study notes.
  - **Realiology**: Next-generation Sanatana Dharma knowledge retrieval engine based on RAG architecture.
- **🔄 Silent Auto-Update System**:
  - Client-side background version checker (`version.json`) that silently reloads updated assets without disrupting active study sessions.
- **📚 Unified Documentation & SEO/GEO/AEO (`pages/docs.html`, `robots.txt`, `btechxmap.xml`, `llms.txt`, `llms-full.txt`)**:
  - Dedicated `docs.html` with Privacy Policy, Terms & Conditions, and System AI Classification, plus `robots.txt`, `/sitemap.xml`, `btechxmap.xml`, `llms.txt`, `llms-full.txt`, and `/.well-known/llms.txt` for search engines and AI crawlers.

---

## 🛠️ Tech Stack

- **Frontend**: HTML5, Vanilla CSS3 (Custom Variables, Glassmorphism, GPU Acceleration), JavaScript (ES6+).
- **Backend & Auth**: Python 3, FastAPI, Uvicorn, Pydantic, Supabase Auth & PostgreSQL (`psycopg2`).
- **Fonts & Icons**: Google Fonts (Poppins, Inter, Dancing Script, Fira Code, Outfit), FontAwesome 6.5.1, dotLottie Web Component, KaTeX, html2pdf.js.
- **Hosting & Deployment**: Vercel (`btechx.online` on `main`).
- **Version Control**: Git & GitHub.

---

## 📂 Project Structure

```dir
BTechX/
├── api/                  # Vercel serverless FastAPI entrypoint (index.py)
├── backend/              # FastAPI app, auth, DB, RAG XChat, Drive sync & paper engine
│   ├── core/             # Infrastructure: AES-256-GCM / payload crypto & DB pool/schema
│   ├── video_recommender/# Google Sheets & Postgres video cache + recommendation router
│   └── ...               # app.py, auth.py, db.py, email_service.py, drive_sync.py, xchat.py, paper_engine.py
├── pages/                # All HTML pages (except index.html)
│   ├── 1stYearSub/       # 1st Year Subject pages (math1.html, cse.html, bee.html, etc.)
│   ├── 2ndYearSub/       # 2nd Year Subject pages (dmgt.html, dbe.html, dccn.html, co.html, etc.)
│   ├── login.html        # Sign In / Google OAuth / 6-box Email OTP
│   ├── xchat.html        # XChat AI Tutor workspace
│   ├── paper.html        # Model Paper generator (desktop)
│   ├── articles.html     # Featured, Interactive Websites, Videos & Research Paper tabs
│   ├── syllabus.html     # Syllabus directory (auto-synced with pdf-links.json)
│   ├── profile.html      # Account, Public Profile (/u/<id>), Appearance, XChat & Delete Account
│   ├── docs.html         # Unified Privacy Policy, Terms & System AI Classification
│   ├── video-viewer.html # Single-page video viewer
│   ├── viewer.html       # Document / PDF viewer (/v short route)
│   └── ...               # about.html, terms.html, privacy.html
├── tests/                # Unit tests (test_email_otp.py)
├── images/               # Unified image assets (logo.png, previews & articles/)
├── assets/
│   ├── css/              # Extracted page stylesheets (login.css, legal.css)
│   └── js/               # Core utilities (core/api.js, core/utils.js), page scripts (pages/login.js), nav.js, pdf-modal.js
├── Data/                 # pdf-links.json & Question Bank CSVs/diagrams
├── docs/
│   └── ai/               # AI index guides (forchatgpt.txt, forclaude.txt, forgemini.txt, forprometheus.txt, forsarvam.txt)
├── android/              # Capacitor Android project
├── index.html            # Main Landing Homepage (public, kept at root)
├── styles.css            # Main Design System & Responsive Stylesheet
├── main.py               # Local FastAPI/Uvicorn entry script
├── vercel.json           # Vercel deployment & routing config
├── requirements.txt      # Python dependencies
├── .env.example          # Environment variables template (no secrets)
├── version.json          # Live deployment version tracker
└── README.md             # Project Documentation
```

---

## 💻 Local Setup & Development

1. **Clone the Repository**:
   ```bash
   git clone https://github.com/devakalpyrate/yourclg.git
   cd yourclg
   ```

2. **Install Dependencies & Configure `.env`**:
   ```bash
   pip install -r requirements.txt
   cp .env.example .env
   ```
   Fill in your Supabase & auth variables inside `.env`.

3. **Run Locally**:
   ```bash
   python main.py
   ```
   Then open `http://127.0.0.1:8000` in your browser.

### Adding a New Subject / Feature
- **New Subject / Syllabus PDF:** Add the entry in `Data/pdf-links.json` (and link it in `pages/syllabus.html`); `assets/js/pdf-modal.js` automatically unlocks rows/cards and opens PDFs in `/v`.
- **New Backend API Route:** Create a FastAPI `APIRouter` under `backend/` (reusing `backend/core/database.py` & `backend/core/crypto.py`) and register it in `backend/app.py`.
- **New Frontend Page:** Add the HTML file in `pages/`, place its CSS/JS in `assets/css/` and `assets/js/pages/`, and reuse `assets/js/core/api.js` and `assets/js/core/utils.js`.

---

## 📜 License

This project is dual-licensed under either:

- **MIT License** ([LICENSE-MIT](LICENSE-MIT) or [opensource.org/licenses/MIT](https://opensource.org/licenses/MIT))
- **Apache License, Version 2.0** ([LICENSE-APACHE](LICENSE-APACHE) or [apache.org/licenses/LICENSE-2.0](https://www.apache.org/licenses/LICENSE-2.0))

at your option. See the [LICENSE](LICENSE) file for complete details.

---

## 👨‍💻 Author & Support

Developed with ❤️ by **Subham Moharana (BTechX)**.

- 💼 **LinkedIn**: [Subham Moharana](https://www.linkedin.com/in/subhammoharana2007/?locale=en-US)
- 📸 **Instagram**: [@mr.backbencher.007.in](https://www.instagram.com/mr.backbencher.007.in)
- 📧 **Support Email**: [btechx.support@gmail.com](mailto:btechx.support@gmail.com)

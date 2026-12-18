(function (global) {
  "use strict";

  async function request(url, options, fallbackMessage) {
    const opts = Object.assign({ credentials: "same-origin" }, options || {});
    let res;
    try {
      res = await fetch(url, opts);
    } catch (err) {
      throw new Error("Network error. Check your connection and try again.");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || fallbackMessage || "Request failed.");
    }
    return data;
  }

  function postJSON(url, body, fallbackMessage, extraHeaders) {
    return request(
      url,
      {
        method: "POST",
        headers: Object.assign(
          { "Content-Type": "application/json" },
          extraHeaders || {},
        ),
        body: JSON.stringify(body || {}),
      },
      fallbackMessage,
    );
  }

  function getJSON(url, fallbackMessage, token) {
    const headers = token && token !== "cookie" ? { Authorization: `Bearer ${token}` } : undefined;
    return request(url, { headers, cache: "no-store" }, fallbackMessage);
  }

  function clearClientSession() {
    try {
      localStorage.removeItem("btechx_access_token");
      localStorage.removeItem("btechx_token");
      localStorage.removeItem("btechx_user");
      localStorage.removeItem("btechx_drive_ok");
      localStorage.removeItem("btechx_drive_had_backup");
      sessionStorage.removeItem("btechx_cookie_synced");
      sessionStorage.removeItem("btechx_me_ts");
    } catch (e) {}
  }

  global.BTechXApi = {
    request,
    postJSON,
    getJSON,
    clearClientSession,
  };
})(window);

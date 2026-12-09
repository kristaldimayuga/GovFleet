/* GovFleet: small helpers shared by the request pages (My requests, Requests).
 * Talks to Django only through the JSON API. Server text is always inserted
 * with textContent, never innerHTML, to avoid XSS. */
(function () {
  "use strict";

  const MESSAGES = {
    unavailable: "GovFleet is temporarily unavailable. Please try again in a moment.",
    network: "Network error. Please check your connection and try again.",
    generic: "Something went wrong. Please try again later.",
  };

  // Error whose message is safe and meant to be shown to the user.
  class UserFacingError extends Error {}
  class NotAuthenticatedError extends Error {}

  function getCookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function api(url, options = {}) {
    let response;
    try {
      response = await fetch(url, {
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRFToken": getCookie("csrftoken"),
        },
        ...options,
      });
    } catch (_) {
      throw new UserFacingError(MESSAGES.network);
    }
    if (response.status === 401) {
      const login = document.body.dataset.loginUrl || "/accounts/login/";
      window.location.href = `${login}?next=${encodeURIComponent(window.location.pathname)}`;
      throw new NotAuthenticatedError("Not authenticated");
    }
    if (response.status === 503) throw new UserFacingError(MESSAGES.unavailable);
    let body = null;
    try { body = await response.json(); } catch (_) { /* empty body */ }
    return { status: response.status, body };
  }

  function formatRange(start, end) {
    const s = new Date(start);
    const e = new Date(end);
    const date = { dateStyle: "medium" };
    const time = { timeStyle: "short" };
    const sameDay = s.toDateString() === e.toDateString();
    return sameDay
      ? `${s.toLocaleDateString(undefined, date)}, ${s.toLocaleTimeString(undefined, time)} – ${e.toLocaleTimeString(undefined, time)}`
      : `${s.toLocaleString(undefined, { ...date, ...time })} – ${e.toLocaleString(undefined, { ...date, ...time })}`;
  }

  // Build an element: el("td", {className: "mono"}, "text", childNode, ...)
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    Object.entries(props).forEach(([key, value]) => {
      if (key === "dataset") Object.assign(node.dataset, value);
      else if (key in node) node[key] = value;
      else node.setAttribute(key, value);
    });
    children.flat().forEach((child) => {
      if (child === null || child === undefined || child === false) return;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function statusPill(status) {
    const label = status.charAt(0) + status.slice(1).toLowerCase();
    return el("span", { className: `status-pill status-${status.toLowerCase()}` }, label);
  }

  function showAlert(box, kind, heading, items = []) {
    box.className = `alert ${kind}`;
    box.replaceChildren(el("strong", {}, heading));
    if (items.length) box.append(el("ul", {}, items.map((text) => el("li", {}, text))));
    box.hidden = false;
  }

  function errorText(err) {
    return err instanceof UserFacingError ? err.message : MESSAGES.generic;
  }

  // First message out of a DRF error body ({"detail": ...} or {"field": [...]}).
  function bodyMessage(body, fallback) {
    if (!body) return fallback;
    if (typeof body.detail === "string") return body.detail;
    const first = Object.values(body)[0];
    if (Array.isArray(first) && first.length) return String(first[0]);
    return fallback;
  }

  // Who made a request, for staff pages: the name if set, else the email.
  function personLabel(name, email) {
    return name || email;
  }

  // Name with the email underneath (or just the email if there's no name).
  function personBlock(name, email) {
    return name ? [name, el("span", { className: "person-email" }, email)] : [email];
  }

  // Merge, so helpers added by other files (e.g. pdf.js) survive load order.
  window.GovFleet = Object.assign(window.GovFleet || {}, {
    api, formatRange, el, statusPill, showAlert, errorText, bodyMessage, personLabel, personBlock,
    UserFacingError, NotAuthenticatedError,
  });
})();

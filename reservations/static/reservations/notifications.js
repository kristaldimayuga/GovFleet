/* GovFleet: the bell menu. Shows the signed-in user's notifications
 * (requests approved, rejected or expired, and trip reminders) and the
 * unread count, on every page.
 *
 * Self-contained so it works on pages that don't load common.js. Talks to
 * Django only through the JSON API. Server text is always inserted with
 * textContent, never innerHTML, to avoid XSS. */
(function () {
  "use strict";

  const root = document.getElementById("notifications");
  if (!root) return;

  const toggle = document.getElementById("notifications-toggle");
  const panel = document.getElementById("notifications-panel");
  const list = document.getElementById("notifications-list");
  const statusLine = document.getElementById("notifications-status");
  const countBadge = document.getElementById("notifications-count");
  const markAllButton = document.getElementById("notifications-mark-all");

  // Check for new notifications this often while the tab is visible.
  const POLL_MS = 60 * 1000;
  let pollTimer = null;

  function getCookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function api(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRFToken": getCookie("csrftoken"),
      },
      ...options,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  function el(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    children.forEach((child) => {
      if (child === null || child === undefined || child === false) return;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function setUnread(count) {
    countBadge.textContent = String(count);
    countBadge.hidden = count < 1;
    toggle.setAttribute("aria-label", count > 0 ? `Notifications, ${count} unread` : "Notifications");
    markAllButton.disabled = count < 1;
  }

  function timeAgo(iso) {
    const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (seconds < 60) return "just now";
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} h ago`;
    const days = Math.floor(hours / 24);
    if (days < 7) return `${days} day${days === 1 ? "" : "s"} ago`;
    return new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
  }

  function formatRange(start, end) {
    const s = new Date(start);
    const e = new Date(end);
    const opts = { dateStyle: "medium", timeStyle: "short" };
    return s.toDateString() === e.toDateString()
      ? `${s.toLocaleString(undefined, opts)} – ${e.toLocaleTimeString(undefined, { timeStyle: "short" })}`
      : `${s.toLocaleString(undefined, opts)} – ${e.toLocaleString(undefined, opts)}`;
  }

  // What each kind of notification looks like in the menu.
  const PILLS = {
    APPROVED: { label: "Approved", className: "status-approved" },
    REJECTED: { label: "Rejected", className: "status-rejected" },
    EXPIRED: { label: "Expired", className: "status-expired" },
    REMINDER: { label: "Reminder", className: "status-reminder" },
  };

  function details(n) {
    const s = n.subject;
    const lines = [];
    if (s.type === "reservation") {
      lines.push(`${s.vehicle.plate_number} — ${s.vehicle.name}`);
      lines.push(formatRange(s.start_time, s.end_time));
    } else {
      lines.push(`${s.vehicle_type}, ${s.capacity} seats`);
      if (n.decision === "APPROVED" && s.fulfilled_by) {
        lines.push(`Added to the fleet: ${s.fulfilled_by.plate_number} — ${s.fulfilled_by.name}`);
      }
    }
    // The request may have changed since, e.g. approved and later cancelled.
    // A reminder is about an approved trip; mention it only if that changed.
    const expected = n.decision === "REMINDER" ? "APPROVED" : n.decision;
    if (s.status !== expected && !(n.decision === "REMINDER" && s.status === "ONGOING")) {
      lines.push(`Now: ${s.status.toLowerCase()}`);
    }
    return lines;
  }

  function render(items) {
    list.replaceChildren();
    statusLine.hidden = items.length > 0;
    statusLine.textContent = "No notifications yet. You'll see here when your requests are decided, and reminders before your trips.";
    items.forEach((n) => {
      const pill = PILLS[n.decision] || { label: n.decision, className: "" };
      const body = el("a", "notification-link",
        el("span", `status-pill ${pill.className}`, pill.label),
        el("span", "notification-title", n.title),
        ...details(n).map((line) => el("span", "notification-detail", line)),
        n.decision === "REJECTED" && n.subject.rejection_reason
          ? el("span", "notification-reason", `Reason: ${n.subject.rejection_reason}`)
          : null,
        el("span", "notification-time", timeAgo(n.created_at)),
      );
      body.href = n.link;
      body.addEventListener("click", (event) => {
        // Already on that page: a bare #hash change wouldn't reload it, so the
        // list would keep its old statuses and not highlight the request.
        const target = new URL(n.link, window.location.href);
        if (target.pathname === window.location.pathname) {
          event.preventDefault();
          history.replaceState(null, "", target.pathname + target.hash);
          window.location.reload();
        }
      });
      const item = el("li", `notification${n.is_read ? "" : " unread"}`, body);
      if (!n.is_read) item.append(el("span", "visually-hidden", " (new)"));
      list.append(item);
    });
  }

  async function refreshCount() {
    try {
      const data = await api(root.dataset.listUrl);
      setUnread(data.unread);
    } catch (_) {
      // Keep the last count; the page itself reports outages.
    }
  }

  async function openPanel() {
    panel.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    statusLine.hidden = false;
    statusLine.textContent = "Loading…";
    try {
      const data = await api(root.dataset.listUrl);
      render(data.results);
      setUnread(data.unread);
      // Opening the menu counts as reading what it shows. The unread
      // highlight stays until the menu is closed, so it's clear what's new.
      const unreadIds = data.results.filter((n) => !n.is_read).map((n) => n.id);
      if (unreadIds.length) {
        const result = await api(root.dataset.readUrl, { method: "POST", body: JSON.stringify({ ids: unreadIds }) });
        setUnread(result.unread);
      }
    } catch (_) {
      list.replaceChildren();
      statusLine.hidden = false;
      statusLine.textContent = "Could not load notifications. Please try again in a moment.";
    }
  }

  function closePanel({ restoreFocus = false } = {}) {
    if (panel.hidden) return;
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    list.querySelectorAll(".notification.unread").forEach((item) => item.classList.remove("unread"));
    if (restoreFocus) toggle.focus();
  }

  toggle.addEventListener("click", () => (panel.hidden ? openPanel() : closePanel()));

  markAllButton.addEventListener("click", async () => {
    markAllButton.disabled = true;
    try {
      const result = await api(root.dataset.readUrl, { method: "POST", body: "{}" });
      setUnread(result.unread);
      list.querySelectorAll(".notification.unread").forEach((item) => item.classList.remove("unread"));
    } catch (_) {
      markAllButton.disabled = false;
    }
  });

  document.addEventListener("click", (event) => {
    if (!root.contains(event.target)) closePanel();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) closePanel({ restoreFocus: true });
  });

  function startPolling() {
    if (pollTimer === null) pollTimer = window.setInterval(refreshCount, POLL_MS);
  }
  function stopPolling() {
    if (pollTimer !== null) window.clearInterval(pollTimer);
    pollTimer = null;
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopPolling();
    } else {
      refreshCount();
      startPolling();
    }
  });

  setUnread(Number(countBadge.textContent) || 0);
  if (!document.hidden) startPolling();
})();

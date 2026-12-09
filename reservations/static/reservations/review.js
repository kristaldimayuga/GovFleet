/* GovFleet: "Requests" page for Admins and Schedulers. Approve / Reject. */
(function () {
  "use strict";

  const { api, formatRange, el, statusPill, showAlert, errorText, bodyMessage, NotAuthenticatedError, personLabel, personBlock, UserFacingError } = window.GovFleet;

  const root = document.getElementById("review");
  const rows = document.getElementById("rows");
  const listStatus = document.getElementById("list-status");
  const result = document.getElementById("result");
  const filterButtons = [...root.querySelectorAll(".filters button")];
  const urlFor = (template, id) => template.replace("/0/", `/${encodeURIComponent(id)}/`);
  const EMPTY = {
    PENDING: "No pending requests. You're all caught up.",
    APPROVED: "No approved requests yet.",
    REJECTED: "No rejected requests.",
    CANCELLED: "No cancelled requests.",
    ONGOING: "No trips in progress.",
    COMPLETED: "No completed trips yet.",
    EXPIRED: "No expired requests.",
    ALL: "No requests yet.",
  };
  const TICKET_STATUSES = ["APPROVED", "ONGOING", "COMPLETED"];

  // A link from the calendar (…/review/#RES-007) highlights that request.
  let highlight = decodeURIComponent(window.location.hash.slice(1));
  let currentStatus = "PENDING";

  function notes(r) {
    const out = [];
    if (r.status === "PENDING") {
      if (r.has_started) out.push(el("p", { className: "note err" }, "Start time has passed. It can only be rejected."));
      if (r.has_approved_conflict) {
        out.push(el("p", { className: "note err" }, "This vehicle is already approved for another request at this time."));
      }
      if (r.competing_pending) {
        const n = r.competing_pending;
        out.push(el("p", { className: "note warn" }, `${n} other pending request${n === 1 ? "" : "s"} for this vehicle and time.`));
      }
    }
    if (r.status === "REJECTED" && r.rejection_reason) out.push(el("p", { className: "note err" }, `Reason: ${r.rejection_reason}`));
    if (r.reviewed_by && r.status !== "PENDING") out.push(el("p", { className: "note muted" }, `By ${r.reviewed_by}`));
    return out;
  }

  function rejectForm(r, cell) {
    const reason = el("textarea", { rows: 2, maxLength: 500, placeholder: "Reason (shown to the requester)", "aria-label": `Reason for rejecting ${r.display_id}` });
    const error = el("p", { className: "field-error" });
    const form = el("form", { className: "reject-form" },
      reason, error,
      el("div", { className: "row-actions" },
        el("button", { type: "submit", className: "reject" }, "Confirm reject"),
        el("button", { type: "button", onclick: () => form.remove() }, "Back"),
      ),
    );
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!reason.value.trim()) {
        error.textContent = "Please give a reason.";
        reason.focus();
        return;
      }
      act(r, "reject", { reason: reason.value.trim() });
    });
    cell.append(form);
    reason.focus();
  }

  async function downloadTicket(r, button) {
    button.disabled = true;
    try {
      const { status, body } = await api(root.dataset.ticketUrlTemplate.replace("/0/", `/${encodeURIComponent(r.id)}/`));
      if (status !== 200) throw new UserFacingError(bodyMessage(body, "Could not create the trip ticket."));
      window.GovFleet.pdf.tripTicket(body);
    } catch (err) {
      if (!(err instanceof NotAuthenticatedError)) showAlert(result, "error", errorText(err));
    } finally {
      button.disabled = false;
    }
  }

  function actionsFor(r) {
    const cell = el("td");
    if (TICKET_STATUSES.includes(r.status)) {
      const ticket = el("button", { type: "button" }, "Trip ticket");
      ticket.addEventListener("click", () => downloadTicket(r, ticket));
      cell.append(el("div", { className: "row-actions" }, ticket));
    }
    if (!r.can_review) return cell;
    const buttons = el("div", { className: "row-actions" });
    if (!r.has_started && !r.has_approved_conflict) {
      buttons.append(el("button", { type: "button", className: "approve", onclick: () => act(r, "approve") }, "Approve"));
    }
    buttons.append(el("button", {
      type: "button",
      className: "reject",
      onclick: () => { if (!cell.querySelector("form")) rejectForm(r, cell); },
    }, "Reject…"));
    cell.append(buttons);
    return cell;
  }

  function render(items) {
    rows.replaceChildren();
    listStatus.hidden = items.length > 0;
    listStatus.textContent = EMPTY[currentStatus];
    items.forEach((r) => {
      const row = el("tr", { id: r.display_id },
        el("td", { className: "mono" }, r.display_id),
        el("td", {}, ...personBlock(r.requester_name, r.requester)),
        el("td", {}, `${r.vehicle.plate_number} — ${r.vehicle.name}`, el("div", { className: "note muted mono" }, r.vehicle.display_id)),
        el("td", {}, formatRange(r.start_time, r.end_time)),
        el("td", {}, r.purpose),
        el("td", {}, statusPill(r.status), notes(r)),
        actionsFor(r),
      );
      if (r.display_id === highlight) row.classList.add("highlight");
      rows.append(row);
    });
    if (highlight) {
      const target = document.getElementById(highlight);
      if (target) target.scrollIntoView({ block: "center" });
      highlight = "";
    }
  }

  async function load() {
    filterButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.status === currentStatus)));
    try {
      const { status, body } = await api(`${root.dataset.listUrl}?${new URLSearchParams({ status: currentStatus })}`);
      if (status === 403) throw new Error("forbidden");
      if (status !== 200 || !Array.isArray(body)) throw new Error("bad response");
      render(body);
    } catch (err) {
      if (err instanceof NotAuthenticatedError) return;
      rows.replaceChildren();
      listStatus.hidden = false;
      listStatus.textContent = "Could not load requests.";
      showAlert(result, "error", err.message === "forbidden" ? "Only Admins and Schedulers can review requests." : errorText(err));
    }
  }

  async function act(r, action, payload = {}) {
    const template = action === "approve" ? root.dataset.approveUrlTemplate : root.dataset.rejectUrlTemplate;
    try {
      const { status, body } = await api(urlFor(template, r.id), { method: "POST", body: JSON.stringify(payload) });
      if (status === 200) {
        const verb = action === "approve" ? "approved" : "rejected";
        showAlert(result, "ok", `${r.display_id} ${verb}.`, [`${personLabel(r.requester_name, r.requester)} — ${r.vehicle.plate_number}, ${formatRange(r.start_time, r.end_time)}`]);
      } else if (status === 409 && body && Array.isArray(body.conflicts) && body.conflicts.length) {
        showAlert(result, "error", body.detail, body.conflicts.map(
          (c) => `${c.display_id} by ${personLabel(c.requester_name, c.requester)}: ${formatRange(c.start_time, c.end_time)} (${c.status.toLowerCase()})`
        ));
      } else {
        showAlert(result, "error", bodyMessage(body, `Could not ${action} ${r.display_id}.`));
      }
    } catch (err) {
      if (err instanceof NotAuthenticatedError) return;
      showAlert(result, "error", errorText(err));
    }
    load();
  }

  filterButtons.forEach((button) => button.addEventListener("click", () => {
    currentStatus = button.dataset.status;
    result.hidden = true;
    load();
  }));

  load();
})();

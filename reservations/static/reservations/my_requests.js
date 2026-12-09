/* GovFleet: "My requests" page. A user's own requests, status and Cancel. */
(function () {
  "use strict";

  const { api, formatRange, el, statusPill, showAlert, errorText, bodyMessage, NotAuthenticatedError, UserFacingError } = window.GovFleet;

  const root = document.getElementById("my-requests");
  const rows = document.getElementById("rows");
  const listStatus = document.getElementById("list-status");
  const result = document.getElementById("result");
  const cancelUrl = (id) => root.dataset.cancelUrlTemplate.replace("/0/", `/${encodeURIComponent(id)}/`);
  const ticketUrl = (id) => root.dataset.ticketUrlTemplate.replace("/0/", `/${encodeURIComponent(id)}/`);
  const TICKET_STATUSES = ["APPROVED", "ONGOING", "COMPLETED"];

  async function downloadTicket(r, button) {
    button.disabled = true;
    try {
      const { status, body } = await api(ticketUrl(r.id));
      if (status !== 200) throw new UserFacingError(bodyMessage(body, "Could not create the trip ticket."));
      window.GovFleet.pdf.tripTicket(body);
    } catch (err) {
      if (!(err instanceof NotAuthenticatedError)) showAlert(result, "error", errorText(err));
    } finally {
      button.disabled = false;
    }
  }

  function ticketButton(r) {
    if (!TICKET_STATUSES.includes(r.status)) return null;
    const button = el("button", { type: "button" }, "Trip ticket");
    button.addEventListener("click", () => downloadTicket(r, button));
    return button;
  }

  function render(items) {
    rows.replaceChildren();
    if (!items.length) {
      listStatus.replaceChildren(
        "You haven't requested a vehicle yet. ",
        el("a", { href: root.dataset.calendarUrl }, "Go to the calendar to make a request.")
      );
      listStatus.hidden = false;
      return;
    }
    listStatus.hidden = true;
    items.forEach((r) => {
      const statusCell = el("td", {}, statusPill(r.status));
      if (r.status === "PENDING") statusCell.append(el("p", { className: "note muted" }, "Waiting for a Scheduler."));
      if (r.status === "EXPIRED") statusCell.append(el("p", { className: "note muted" }, "Nobody reviewed it before the start time."));
      if (r.status === "REJECTED" && r.rejection_reason) {
        statusCell.append(el("p", { className: "note err" }, `Reason: ${r.rejection_reason}`));
      }
      const actions = el("td", {}, el("div", { className: "row-actions" },
        ticketButton(r),
        r.can_cancel && el("button", { type: "button", className: "danger", onclick: () => cancel(r) }, "Cancel"),
      ));
      rows.append(el("tr", { id: r.display_id },
        el("td", { className: "mono" }, r.display_id),
        el("td", {}, `${r.vehicle.plate_number} — ${r.vehicle.name}`, el("div", { className: "note muted mono" }, r.vehicle.display_id)),
        el("td", {}, formatRange(r.start_time, r.end_time)),
        el("td", {}, r.purpose),
        statusCell,
        actions,
      ));
    });
    // A link from the calendar (…/my-requests/#RES-007) highlights that request.
    const target = window.location.hash && document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
    if (target) {
      target.classList.add("highlight");
      target.scrollIntoView({ block: "center" });
      history.replaceState(null, "", window.location.pathname);
    }
  }

  async function load() {
    try {
      const { status, body } = await api(root.dataset.listUrl);
      if (status !== 200 || !Array.isArray(body)) throw new Error("bad response");
      render(body);
    } catch (err) {
      if (err instanceof NotAuthenticatedError) return;
      listStatus.textContent = "Could not load your requests.";
      showAlert(result, "error", errorText(err));
    }
  }

  async function cancel(r) {
    if (!window.confirm(`Cancel request ${r.display_id} for ${r.vehicle.plate_number}, ${formatRange(r.start_time, r.end_time)}?`)) return;
    try {
      const { status, body } = await api(cancelUrl(r.id), { method: "POST", body: "{}" });
      if (status === 200) showAlert(result, "ok", `Request ${r.display_id} was cancelled.`);
      else showAlert(result, "error", bodyMessage(body, "Could not cancel this request."));
    } catch (err) {
      if (err instanceof NotAuthenticatedError) return;
      showAlert(result, "error", errorText(err));
    }
    load();
  }

  load();
})();

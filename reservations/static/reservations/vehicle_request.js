/* GovFleet: "Request a vehicle" page. Ask the Admins to add a kind of
 * vehicle to the fleet, and follow your own requests. */
(function () {
  "use strict";

  const { api, el, statusPill, showAlert, errorText, bodyMessage, NotAuthenticatedError } = window.GovFleet;

  const root = document.getElementById("vehicle-request");
  const form = document.getElementById("request-form");
  const submitButton = form.querySelector("button[type=submit]");
  const rows = document.getElementById("rows");
  const listStatus = document.getElementById("list-status");
  const result = document.getElementById("result");
  const cancelUrl = (id) => root.dataset.cancelUrlTemplate.replace("/0/", `/${encodeURIComponent(id)}/`);
  const fieldError = (name) => form.querySelector(`.field-error[data-for="${name}"]`);

  function clearErrors() {
    form.querySelectorAll(".field-error").forEach((p) => { p.textContent = ""; });
  }

  // Client-side checks mirror the server's; the server is still the authority.
  function validate(data) {
    const errors = {};
    if (!data.vehicle_type) errors.vehicle_type = "Say what kind of vehicle is needed.";
    if (!Number.isInteger(data.capacity) || data.capacity < 1 || data.capacity > 60) errors.capacity = "Seats must be between 1 and 60.";
    if (!data.reason) errors.reason = "Please explain why the fleet needs this vehicle.";
    return errors;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors();
    result.hidden = true;
    const capacityText = form.capacity.value.trim();
    const data = {
      vehicle_type: form.vehicle_type.value.trim(),
      capacity: capacityText === "" ? NaN : Number(capacityText),
      reason: form.reason.value.trim(),
    };
    const errors = validate(data);
    if (Object.keys(errors).length) {
      Object.entries(errors).forEach(([name, message]) => { fieldError(name).textContent = message; });
      form[Object.keys(errors)[0]].focus();
      return;
    }
    submitButton.disabled = true;
    try {
      const { status, body } = await api(root.dataset.createUrl, { method: "POST", body: JSON.stringify(data) });
      if (status === 201) {
        form.reset();
        showAlert(result, "ok", `Request ${body.display_id} was sent to the Admins.`, [`${body.vehicle_type}, ${body.capacity} seats. You'll see the decision below.`]);
        load();
      } else if (status === 400 && body) {
        let shown = false;
        ["vehicle_type", "capacity", "reason"].forEach((name) => {
          if (Array.isArray(body[name]) && body[name].length) { fieldError(name).textContent = body[name][0]; shown = true; }
        });
        if (!shown) showAlert(result, "error", bodyMessage(body, "Could not send your request."));
      } else if (status === 429) {
        showAlert(result, "error", "You've sent many requests recently. Please try again later.");
      } else {
        showAlert(result, "error", bodyMessage(body, "Could not send your request."));
      }
    } catch (err) {
      if (!(err instanceof NotAuthenticatedError)) showAlert(result, "error", errorText(err));
    } finally {
      submitButton.disabled = false;
    }
  });

  function statusCell(r) {
    const cell = el("td", {}, statusPill(r.status));
    if (r.status === "PENDING") cell.append(el("p", { className: "note muted" }, "Waiting for an Admin."));
    if (r.status === "APPROVED" && r.fulfilled_by) {
      const v = r.fulfilled_by;
      cell.append(el("p", { className: "note" },
        `Fulfilled by ${v.plate_number} — ${v.name} (${v.display_id}). `,
        el("a", { href: root.dataset.calendarUrl }, "Reserve it on the calendar."),
      ));
    }
    if (r.status === "REJECTED" && r.rejection_reason) cell.append(el("p", { className: "note err" }, `Reason: ${r.rejection_reason}`));
    return cell;
  }

  function render(items) {
    rows.replaceChildren();
    listStatus.hidden = items.length > 0;
    listStatus.textContent = "You haven't requested a vehicle for the fleet yet.";
    items.forEach((r) => {
      rows.append(el("tr", { id: r.display_id },
        el("td", { className: "mono" }, r.display_id),
        el("td", {}, r.vehicle_type),
        el("td", {}, String(r.capacity)),
        el("td", {}, r.reason),
        statusCell(r),
        el("td", {}, el("div", { className: "row-actions" },
          r.can_cancel && el("button", { type: "button", className: "danger", onclick: () => cancel(r) }, "Cancel"),
        )),
      ));
    });
    // A link from a notification (…/request-vehicle/#VRQ-007) highlights that request.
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
      listStatus.hidden = false;
      listStatus.textContent = "Could not load your vehicle requests.";
      showAlert(result, "error", errorText(err));
    }
  }

  async function cancel(r) {
    if (!window.confirm(`Cancel vehicle request ${r.display_id} (${r.vehicle_type}, ${r.capacity} seats)?`)) return;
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

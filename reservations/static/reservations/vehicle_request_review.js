/* GovFleet: "Vehicle requests" page for Admins. Approve by registering the
 * new vehicle found for the request, or reject with a reason. */
(function () {
  "use strict";

  const { api, el, statusPill, showAlert, errorText, bodyMessage, NotAuthenticatedError, personLabel, personBlock } = window.GovFleet;

  const root = document.getElementById("vehicle-request-review");
  const rows = document.getElementById("rows");
  const listStatus = document.getElementById("list-status");
  const result = document.getElementById("result");
  const filterButtons = [...root.querySelectorAll(".filters button")];
  const urlFor = (template, id) => template.replace("/0/", `/${encodeURIComponent(id)}/`);
  const EMPTY = {
    PENDING: "No pending vehicle requests. You're all caught up.",
    APPROVED: "No approved vehicle requests yet.",
    REJECTED: "No rejected vehicle requests.",
    CANCELLED: "No cancelled vehicle requests.",
    ALL: "No vehicle requests yet.",
  };

  let currentStatus = "PENDING";

  function notes(r) {
    const out = [];
    if (r.status === "APPROVED" && r.fulfilled_by) {
      out.push(el("p", { className: "note" }, `Fulfilled by ${r.fulfilled_by.plate_number} (${r.fulfilled_by.display_id})`));
    }
    if (r.status === "REJECTED" && r.rejection_reason) out.push(el("p", { className: "note err" }, `Reason: ${r.rejection_reason}`));
    if (r.reviewed_by && r.status !== "PENDING") out.push(el("p", { className: "note muted" }, `By ${r.reviewed_by}`));
    return out;
  }

  // "Register the vehicle" form: the new vehicle the Admin found for this
  // request. Pre-filled with what was requested; plate and make/model are new.
  function approveForm(r, cell) {
    const field = (name, label, props) => {
      const input = el("input", { name, id: `${r.display_id}-${name}`, ...props });
      const error = el("p", { className: "field-error", dataset: { for: name } });
      return { input, error, node: el("div", {}, el("label", { htmlFor: input.id }, label), input, error) };
    };
    const fields = {
      plate_number: field("plate_number", "Plate number", { maxLength: 20, required: true, autocomplete: "off", placeholder: "e.g. NBC 1234" }),
      name: field("name", "Make and model", { maxLength: 100, required: true, autocomplete: "off", placeholder: "e.g. Hino RK1J" }),
      vehicle_type: field("vehicle_type", "Vehicle type", { maxLength: 50, required: true, value: r.vehicle_type }),
      capacity: field("capacity", "Seats", { type: "number", min: 1, max: 60, step: 1, required: true, value: String(r.capacity) }),
    };
    const seatWarning = el("p", { className: "note warn", hidden: true });
    const checkSeats = () => {
      const seats = Number(fields.capacity.input.value);
      const fewer = Number.isInteger(seats) && seats > 0 && seats < r.capacity;
      seatWarning.hidden = !fewer;
      seatWarning.textContent = fewer ? `Fewer seats than requested (${seats} of ${r.capacity}). You can still register it.` : "";
      return fewer;
    };
    fields.capacity.input.addEventListener("input", checkSeats);

    const form = el("form", { className: "register-form" },
      el("p", { className: "note muted" }, `Requested: ${r.vehicle_type}, ${r.capacity} seats.`),
      Object.values(fields).map((f) => f.node),
      seatWarning,
      el("div", { className: "row-actions" },
        el("button", { type: "submit", className: "approve" }, "Register and approve"),
        el("button", { type: "button", onclick: () => form.remove() }, "Back"),
      ),
    );
    form.showErrors = (errors) => {
      Object.values(fields).forEach((f) => { f.error.textContent = ""; });
      let first = null;
      Object.entries(errors).forEach(([name, message]) => {
        if (!fields[name]) return;
        fields[name].error.textContent = message;
        first = first || fields[name].input;
      });
      if (first) first.focus();
      return first !== null;
    };

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const capacityText = fields.capacity.input.value.trim();
      const data = {
        plate_number: fields.plate_number.input.value.trim(),
        name: fields.name.input.value.trim(),
        vehicle_type: fields.vehicle_type.input.value.trim(),
        capacity: capacityText === "" ? NaN : Number(capacityText),
      };
      const errors = {};
      if (!data.plate_number) errors.plate_number = "Enter the plate number.";
      if (!data.name) errors.name = "Enter the make and model.";
      if (!data.vehicle_type) errors.vehicle_type = "Enter the vehicle type.";
      if (!Number.isInteger(data.capacity) || data.capacity < 1 || data.capacity > 60) errors.capacity = "Seats must be between 1 and 60.";
      if (form.showErrors(errors)) return;
      if (checkSeats() && !window.confirm(
        `${r.display_id} asked for ${r.capacity} seats, but this vehicle has ${data.capacity}. Register it and approve anyway?`
      )) return;
      act(r, "approve", data, form);
    });
    cell.append(form);
    fields.plate_number.input.focus();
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

  function actionsFor(r) {
    const cell = el("td");
    if (!r.can_review) return cell;
    const openOnly = (builder) => () => { if (!cell.querySelector("form")) builder(r, cell); };
    cell.append(el("div", { className: "row-actions" },
      el("button", { type: "button", className: "approve", onclick: openOnly(approveForm) }, "Approve…"),
      el("button", { type: "button", className: "reject", onclick: openOnly(rejectForm) }, "Reject…"),
    ));
    return cell;
  }

  function render(items) {
    rows.replaceChildren();
    listStatus.hidden = items.length > 0;
    listStatus.textContent = EMPTY[currentStatus];
    items.forEach((r) => {
      rows.append(el("tr", { id: r.display_id },
        el("td", { className: "mono" }, r.display_id),
        el("td", {}, ...personBlock(r.requester_name, r.requester)),
        el("td", {}, r.vehicle_type),
        el("td", {}, String(r.capacity)),
        el("td", {}, r.reason),
        el("td", {}, statusPill(r.status), notes(r)),
        actionsFor(r),
      ));
    });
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
      listStatus.textContent = "Could not load vehicle requests.";
      showAlert(result, "error", err.message === "forbidden" ? "Only Admins can review vehicle requests." : errorText(err));
    }
  }

  async function act(r, action, payload, form = null) {
    const template = action === "approve" ? root.dataset.approveUrlTemplate : root.dataset.rejectUrlTemplate;
    try {
      const { status, body } = await api(urlFor(template, r.id), { method: "POST", body: JSON.stringify(payload) });
      if (status === 200) {
        const v = body.fulfilled_by;
        const detail = action === "approve" && v
          ? `${v.plate_number} — ${v.name} (${v.display_id}, ${v.capacity} seats) was added to the fleet for ${personLabel(r.requester_name, r.requester)}.`
          : `${r.vehicle_type}, ${r.capacity} seats — ${personLabel(r.requester_name, r.requester)}`;
        showAlert(result, "ok", `${r.display_id} ${action === "approve" ? "approved" : "rejected"}.`, [detail]);
      } else if (status === 400 && form && form.showErrors && body) {
        // Field errors (e.g. plate already registered) stay on the form.
        const errors = {};
        Object.entries(body).forEach(([name, messages]) => {
          if (Array.isArray(messages) && messages.length) errors[name] = String(messages[0]);
        });
        if (!form.showErrors(errors)) showAlert(result, "error", bodyMessage(body, `Could not ${action} ${r.display_id}.`));
        return; // keep the form open so the Admin can fix it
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

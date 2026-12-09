/* GovFleet: Reports page (Admins/Schedulers). Preview the vehicle
 * utilization report for a date range and download it as a PDF. */
(function () {
  "use strict";

  const { api, el, errorText, bodyMessage, NotAuthenticatedError } = window.GovFleet;

  const root = document.getElementById("reports");
  const form = document.getElementById("report-form");
  const startInput = document.getElementById("report-start");
  const endInput = document.getElementById("report-end");
  const downloadButton = document.getElementById("report-download");
  const errorLine = document.getElementById("report-error");
  const summary = document.getElementById("report-summary");
  const table = document.getElementById("report-table");
  const rows = document.getElementById("report-rows");
  const statusLine = document.getElementById("report-status");
  let report = null;

  function isoDate(d) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  // Default: this month so far.
  const today = new Date();
  startInput.value = isoDate(new Date(today.getFullYear(), today.getMonth(), 1));
  endInput.value = isoDate(today);

  function clear() {
    report = null;
    downloadButton.disabled = true;
    summary.hidden = true;
    table.hidden = true;
    rows.replaceChildren();
  }

  function stat(label, value) {
    return el("div", { className: "stat" }, el("span", { className: "stat-label" }, label), el("strong", {}, value));
  }

  function render(data) {
    report = data;
    downloadButton.disabled = false;
    summary.replaceChildren(
      stat("Trips", String(data.totals.trips)),
      stat("Hours booked", String(data.totals.hours)),
      stat("Average utilization", `${data.totals.utilization}%`),
      stat("Vehicles", String(data.totals.vehicles)),
    );
    summary.hidden = false;
    if (!data.has_data) {
      table.hidden = true;
      statusLine.hidden = false;
      statusLine.textContent = `No trips between ${data.period_display}.`;
      return;
    }
    statusLine.hidden = true;
    rows.replaceChildren(...data.vehicles.map((v) => el("tr", { className: v.trips ? "" : "muted" },
      el("td", {}, v.name, v.is_active ? null : el("span", { className: "note muted" }, " (inactive)"),
        el("div", { className: "note muted mono" }, v.display_id)),
      el("td", { className: "mono" }, v.plate_number),
      el("td", { className: "num" }, String(v.trips)),
      el("td", { className: "num" }, String(v.hours)),
      el("td", {}, el("div", { className: "util" },
        el("span", { className: "util-bar" }, el("span", { className: "util-fill", style: `width: ${Math.min(100, v.utilization)}%` })),
        `${v.utilization}%`)),
    )));
    table.hidden = false;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorLine.textContent = "";
    clear();
    if (!startInput.value || !endInput.value) {
      errorLine.textContent = "Choose both dates.";
      return;
    }
    if (endInput.value < startInput.value) {
      errorLine.textContent = "The end date can't be before the start date.";
      return;
    }
    statusLine.hidden = false;
    statusLine.textContent = "Loading…";
    try {
      const params = new URLSearchParams({ start: startInput.value, end: endInput.value });
      const { status, body } = await api(`${root.dataset.reportUrl}?${params}`);
      if (status === 200) return render(body);
      statusLine.textContent = "";
      errorLine.textContent = bodyMessage(body, "Could not load the report.");
    } catch (err) {
      if (err instanceof NotAuthenticatedError) return;
      statusLine.textContent = "";
      errorLine.textContent = errorText(err);
    }
  });

  downloadButton.addEventListener("click", () => {
    if (!report) return;
    try {
      window.GovFleet.pdf.utilizationReport(report);
    } catch (_) {
      errorLine.textContent = "Could not create the PDF. Please reload the page and try again.";
    }
  });

  form.requestSubmit();
})();

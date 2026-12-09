/* GovFleet: PDF trip tickets and utilization reports (Phase 5).
 *
 * The server sends structured data (times already formatted in the agency's
 * time zone); this file draws the PDF in the browser with jsPDF
 * (vendor/jspdf-4.2.1, global `window.jspdf`). No server text is ever
 * interpreted as markup: jsPDF draws plain strings.
 *
 *   GovFleet.pdf.tripTicket(ticket)        -> downloads trip-ticket-RES-007.pdf
 *   GovFleet.pdf.utilizationReport(report) -> downloads utilization-<start>-to-<end>.pdf
 */
(function () {
  "use strict";

  const MARGIN = 18;
  const BLUE = [29, 78, 216];
  const DARK = [31, 41, 51];
  const MUTED = [97, 110, 124];
  const LINE = [217, 226, 236];
  const STATUS_LABELS = {
    APPROVED: "Approved", ONGOING: "Ongoing", COMPLETED: "Completed", PENDING: "Pending",
    REJECTED: "Rejected", CANCELLED: "Cancelled", EXPIRED: "Expired",
  };

  // The standard PDF fonts only cover Latin-1 (so "ñ" is fine): swap common
  // typographic characters for plain ones and drop anything else they lack.
  function pdfText(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/[‘’]/g, "'")
      .replace(/[“”]/g, '"')
      .replace(/[–—−]/g, "-")
      .replace(/…/g, "...")
      .replace(/₱/g, "PHP ")
      .replace(/[^\u0000-ÿ]/g, "?");
  }

  function newDocument() {
    if (!window.jspdf || !window.jspdf.jsPDF) throw new Error("PDF library not loaded");
    return new window.jspdf.jsPDF({ unit: "mm", format: "a4" });
  }

  function pageWidth(doc) { return doc.internal.pageSize.getWidth(); }
  function pageHeight(doc) { return doc.internal.pageSize.getHeight(); }

  function setText(doc, size, style = "normal", color = DARK) {
    doc.setFont("helvetica", style);
    doc.setFontSize(size);
    doc.setTextColor(...color);
  }

  // Blue band with the system name and the document title. Returns the y
  // position where content starts.
  function header(doc, title, subtitle) {
    const w = pageWidth(doc);
    doc.setFillColor(...BLUE);
    doc.rect(0, 0, w, 28, "F");
    setText(doc, 10, "bold", [255, 255, 255]);
    doc.text("GovFleet", MARGIN, 11);
    setText(doc, 18, "bold", [255, 255, 255]);
    doc.text(pdfText(title), MARGIN, 21);
    if (subtitle) {
      setText(doc, 10, "normal", [255, 255, 255]);
      doc.text(pdfText(subtitle), w - MARGIN, 21, { align: "right" });
    }
    return 40;
  }

  // "Generated ..." and "Page x of y" on every page.
  function footers(doc, generatedAt) {
    const pages = doc.getNumberOfPages();
    for (let i = 1; i <= pages; i += 1) {
      doc.setPage(i);
      const y = pageHeight(doc) - 10;
      doc.setDrawColor(...LINE);
      doc.line(MARGIN, y - 5, pageWidth(doc) - MARGIN, y - 5);
      setText(doc, 8, "normal", MUTED);
      doc.text(pdfText(`Generated ${generatedAt}`), MARGIN, y);
      doc.text(`Page ${i} of ${pages}`, pageWidth(doc) - MARGIN, y, { align: "right" });
    }
  }

  function sectionTitle(doc, y, text) {
    setText(doc, 9, "bold", BLUE);
    doc.text(pdfText(text.toUpperCase()), MARGIN, y);
    doc.setDrawColor(...LINE);
    doc.line(MARGIN, y + 2, pageWidth(doc) - MARGIN, y + 2);
    return y + 9;
  }

  // Label/value rows; long values wrap. Returns the next y.
  function fields(doc, y, rows) {
    const labelWidth = 38;
    const valueWidth = pageWidth(doc) - MARGIN * 2 - labelWidth;
    rows.forEach(([label, value]) => {
      setText(doc, 10, "normal", MUTED);
      doc.text(pdfText(label), MARGIN, y);
      setText(doc, 10, "normal", DARK);
      const lines = doc.splitTextToSize(pdfText(value || "-"), valueWidth);
      doc.text(lines, MARGIN + labelWidth, y);
      y += Math.max(1, lines.length) * 5 + 2;
    });
    return y + 4;
  }

  // Truncate to fit a table cell.
  function fit(doc, text, width) {
    let value = pdfText(text);
    if (doc.getTextWidth(value) <= width) return value;
    while (value.length > 1 && doc.getTextWidth(`${value}...`) > width) value = value.slice(0, -1);
    return `${value}...`;
  }

  // --- Trip ticket ------------------------------------------------------------------

  function tripTicket(t) {
    const doc = newDocument();
    let y = header(doc, "Trip Ticket");

    setText(doc, 22, "bold", DARK);
    doc.text(pdfText(t.display_id), MARGIN, y + 4);
    setText(doc, 11, "bold", BLUE);
    doc.text(pdfText(STATUS_LABELS[t.status] || t.status), pageWidth(doc) - MARGIN, y + 4, { align: "right" });
    y += 16;

    y = sectionTitle(doc, y, "Trip");
    y = fields(doc, y, [
      ["Departure", t.start_display],
      ["Return", t.end_display],
      ["Duration", t.duration_display],
      ["Purpose", t.purpose],
    ]);

    y = sectionTitle(doc, y, "Vehicle");
    y = fields(doc, y, [
      ["Plate number", t.vehicle.plate_number],
      ["Vehicle", t.vehicle.name],
      ["Type", t.vehicle.vehicle_type],
      ["Seats", String(t.vehicle.capacity)],
      ["Vehicle ID", t.vehicle.display_id],
    ]);

    y = sectionTitle(doc, y, "Requested by");
    y = fields(doc, y, [
      ["Name", t.requester.name],
      ["Email", t.requester.email],
    ]);

    y = sectionTitle(doc, y, "Approval");
    const approval = [["Approved on", t.approved_at_display]];
    if (t.approved_by) approval.push(["Approved by", t.approved_by]);
    y = fields(doc, y, approval);

    // Signature lines for dispatch.
    y = Math.max(y + 10, pageHeight(doc) - 55);
    const half = (pageWidth(doc) - MARGIN * 2 - 16) / 2;
    [["Requester", MARGIN], ["Dispatcher", MARGIN + half + 16]].forEach(([label, x]) => {
      doc.setDrawColor(...DARK);
      doc.line(x, y, x + half, y);
      setText(doc, 9, "normal", MUTED);
      doc.text(`${label} signature over printed name`, x, y + 5);
    });

    footers(doc, t.generated_at_display);
    doc.save(`trip-ticket-${t.display_id}.pdf`);
  }

  // --- Utilization report -----------------------------------------------------------

  function summaryBoxes(doc, y, totals) {
    const items = [
      ["Trips", String(totals.trips)],
      ["Hours booked", String(totals.hours)],
      ["Average utilization", `${totals.utilization}%`],
      ["Vehicles", String(totals.vehicles)],
    ];
    const gap = 4;
    const w = (pageWidth(doc) - MARGIN * 2 - gap * (items.length - 1)) / items.length;
    items.forEach(([label, value], i) => {
      const x = MARGIN + i * (w + gap);
      doc.setFillColor(244, 246, 249);
      doc.setDrawColor(...LINE);
      doc.rect(x, y, w, 20, "FD");
      setText(doc, 8, "normal", MUTED);
      doc.text(pdfText(label), x + 4, y + 7);
      setText(doc, 14, "bold", DARK);
      doc.text(pdfText(value), x + 4, y + 16);
    });
    return y + 30;
  }

  const COLUMNS = [
    { key: "display_id", label: "ID", width: 20 },
    { key: "plate_number", label: "Plate", width: 26 },
    { key: "name", label: "Vehicle", width: 56 },
    { key: "trips", label: "Trips", width: 16, align: "right" },
    { key: "hours", label: "Hours", width: 20, align: "right" },
    { key: "utilization", label: "Utilization", width: 36 },
  ];

  function tableHeader(doc, y) {
    let x = MARGIN;
    doc.setFillColor(...BLUE);
    doc.rect(MARGIN, y - 5, pageWidth(doc) - MARGIN * 2, 8, "F");
    setText(doc, 9, "bold", [255, 255, 255]);
    COLUMNS.forEach((c) => {
      const tx = c.align === "right" ? x + c.width - 2 : x + 2;
      doc.text(c.label, tx, y, c.align === "right" ? { align: "right" } : undefined);
      x += c.width;
    });
    return y + 8;
  }

  function vehicleRow(doc, y, row, shade) {
    if (shade) {
      doc.setFillColor(248, 250, 252);
      doc.rect(MARGIN, y - 5, pageWidth(doc) - MARGIN * 2, 7.5, "F");
    }
    let x = MARGIN;
    COLUMNS.forEach((c) => {
      setText(doc, 9, "normal", row.trips ? DARK : MUTED);
      if (c.key === "utilization") {
        // Small bar plus the percentage.
        const barWidth = 18;
        doc.setFillColor(...LINE);
        doc.rect(x + 2, y - 3, barWidth, 3, "F");
        const filled = Math.min(barWidth, (barWidth * row.utilization) / 100);
        if (filled > 0) {
          doc.setFillColor(...BLUE);
          doc.rect(x + 2, y - 3, filled, 3, "F");
        }
        doc.text(`${row.utilization}%`, x + c.width - 2, y, { align: "right" });
      } else {
        const label = c.key === "name" && !row.is_active ? `${row.name} (inactive)` : row[c.key];
        const text = fit(doc, String(label), c.width - 4);
        const tx = c.align === "right" ? x + c.width - 2 : x + 2;
        doc.text(text, tx, y, c.align === "right" ? { align: "right" } : undefined);
      }
      x += c.width;
    });
    return y + 7.5;
  }

  function utilizationReport(r) {
    const doc = newDocument();
    let y = header(doc, "Vehicle Utilization Report", r.period_display);
    y = summaryBoxes(doc, y, r.totals);

    if (!r.has_data) {
      setText(doc, 12, "bold", DARK);
      doc.text("No trips in this period.", MARGIN, y + 4);
      setText(doc, 10, "normal", MUTED);
      doc.text(pdfText(`No approved, ongoing or completed trips between ${r.period_display}.`), MARGIN, y + 11);
      footers(doc, r.generated_at_display);
      doc.save(`utilization-${r.start}-to-${r.end}.pdf`);
      return;
    }

    y = sectionTitle(doc, y, "Usage by vehicle");
    y = tableHeader(doc, y + 2);
    const bottom = pageHeight(doc) - 22;
    r.vehicles.forEach((row, i) => {
      if (y > bottom) {
        doc.addPage();
        y = tableHeader(doc, MARGIN + 4);
      }
      y = vehicleRow(doc, y, row, i % 2 === 1);
    });

    // Requests by status (trips starting in the period).
    const statuses = Object.entries(r.requests_by_status).filter(([, n]) => n > 0);
    if (statuses.length) {
      if (y + 12 + statuses.length * 7 > bottom) {
        doc.addPage();
        y = MARGIN + 4;
      } else {
        y += 6;
      }
      y = sectionTitle(doc, y, "Requests by status");
      y = fields(doc, y, statuses.map(([s, n]) => [STATUS_LABELS[s] || s, String(n)]));
    }

    setText(doc, 8, "normal", MUTED);
    doc.text(
      doc.splitTextToSize(
        "Hours count only the part of each trip inside the period. Utilization is booked hours out of all hours in the period (24 hours a day).",
        pageWidth(doc) - MARGIN * 2
      ),
      MARGIN,
      Math.min(y + 2, bottom)
    );

    footers(doc, r.generated_at_display);
    doc.save(`utilization-${r.start}-to-${r.end}.pdf`);
  }

  window.GovFleet = window.GovFleet || {};
  window.GovFleet.pdf = { tripTicket, utilizationReport };
})();

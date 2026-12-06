"use strict";
const filterForm = document.querySelector("#filters");
const statusText = document.querySelector("#status");
const metricPane = document.querySelector("#metrics");
const tableRows = document.querySelector("#rows");
let active;
const count = new Intl.NumberFormat("en");
const formatRate = (value, top, base) => value === null ? "—" : `${value.toFixed(1)}% (${count.format(top)}/${count.format(base)})`;

function card(label, value, detail) {
  const box = document.createElement("article");
  const h = document.createElement("h2");
  const strong = document.createElement("strong");
  const p = document.createElement("p");
  h.textContent = label;
  strong.textContent = value;
  p.textContent = detail;
  box.append(h, strong, p);
  return box;
}

function render(report) {
  const t = report.totals;
  const small = (value) => value === null ? "—" : `${value.toFixed(1)}%`;
  metricPane.replaceChildren(
    card("First opens", count.format(t.first_opens), "Unique player IDs"),
    card("D1 retention", small(t.d1_percent), `${t.d1_returned} / ${t.d1_eligible} observable players`),
    card("D7 retention", small(t.d7_percent), `${t.d7_returned} / ${t.d7_eligible} observable players`),
    card("Buyer rate", small(t.buyers_percent), `${t.buyers} / ${t.buyers_eligible} observable players`)
  );
  const rows = [];
  for (const r of report.cohorts) {
    const row = document.createElement("tr");
    const day = document.createElement("th");
    day.scope = "row";
    day.textContent = r.day;
    row.append(day);
    for (const value of [
      count.format(r.first_opens),
      formatRate(r.d1_percent, r.d1_returned, r.d1_eligible),
      formatRate(r.d7_percent, r.d7_returned, r.d7_eligible),
      formatRate(r.buyers_percent, r.buyers, r.buyers_eligible),
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    rows.push(row);
  }
  tableRows.replaceChildren(...rows);
  statusText.textContent = rows.length ? `Showing ${report.start} to ${report.end} · as of ${report.as_of} UTC` :
    "No matching first opens for the selected filters.";
}

async function load(params, initialize = false) {
  active?.abort();
  const controller = new AbortController();
  active = controller;
  statusText.textContent = "Loading cohorts…";
  try {
    const response = await fetch(`/api/cohorts?${params}`, {signal: controller.signal});
    const report = await response.json();
    if (!response.ok) throw new Error(report.error || "Cohort report failed");
    if (initialize) {
      for (const name of ["start", "end", "as_of"]) filterForm.elements[name].value = report[name];
    }
    render(report);
  } catch (err) {
    if (err.name !== "AbortError") {
      metricPane.replaceChildren();
      tableRows.replaceChildren();
      statusText.textContent = `Could not load the report: ${err.message}`;
    }
  }
}
filterForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void load(new URLSearchParams(new FormData(filterForm)));
});
void load(new URLSearchParams(), true);

"use strict";

const content = document.querySelector("#content");
const navigation = document.querySelector(".navigation");
const views = {
  gear: {title: "Gear", description: "Six equipment slots and the linked general armory.",
    label: "Gear set IDs", example: "conquest7", levels: [40, 45, 50]},
  trinkets: {title: "Trinkets", description: "Highest-quality stats and shared armories.",
    label: "Trinket IDs", example: "ashford2, conquest7", levels: [40, 45, 50]},
  dragon: {title: "Dragon gear", description: "Chanfron, saddle, and peytral with the linked dragon armory.",
    label: "Dragon gear set IDs", example: "terrorofthetundra", levels: [40, 45, 50]},
  heroes: {title: "Heroes", description: "Signature skills, level unlocks, and Marcher or Council roles.",
    label: "Hero IDs", example: "edmuretully_lordofriverrun, roslinfrey_roseofthecrossings"},
  decks: {title: "Hero decks", description: "Rosters, stat progressions, and cap milestones.",
    label: "Deck IDs", example: "heroic9, mythic9"},
};
const selections = new Map();
let state = {};
let activeView = "updates";
let updateInProgress = false;
let locale = localStorage.getItem("gotc-preview-locale") === "pt-BR" ? "pt-BR" : "en-US";

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(path, payload, download = false) {
  const options = payload ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  } : {};
  const response = await fetch(path, options);
  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error || "Request failed.");
  }
  return download ? response : response.json();
}

function setStatus(element, message, error = false) {
  element.textContent = message;
  element.classList.toggle("error", error);
}

function numberFormat(value, kind, language = locale) {
  if (value === null || value === undefined) return "—";
  if (typeof value !== "number") return value;
  const options = kind === "percent" ? {style: "percent", minimumFractionDigits: 2, maximumFractionDigits: 2}
    : kind === "decimal" || (kind === "number" && !Number.isInteger(value))
      ? {minimumFractionDigits: 3, maximumFractionDigits: 3}
    : {maximumFractionDigits: 8};
  return new Intl.NumberFormat(language, options).format(value);
}

function table(headers, rows, {formats = [], emphasis = [], halfStats = [], statColumn = -1, deck = false} = {}) {
  const wrapper = el("div", null, "table-scroll");
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "Scrollable table");
  const node = el("table", null, deck ? "deck" : "");
  const head = node.createTHead().insertRow();
  headers.forEach((header, column) => {
    const cell = el("th", header);
    cell.scope = "col";
    if (column === statColumn) cell.classList.add("stat-name");
    if (formats.some(row => ["number", "percent", "decimal", "unknown"].includes(row[column]))) cell.classList.add("numeric");
    head.append(cell);
  });
  const body = node.createTBody();
  const bold = new Set(emphasis.map(indices => indices.join(":")));
  const half = new Set(halfStats.map(indices => indices.join(":")));
  rows.forEach((values, index) => {
    const row = body.insertRow();
    values.forEach((value, column) => {
      const kind = formats[index]?.[column];
      const cell = row.insertCell();
      const displayed = value instanceof Node ? value : numberFormat(value, kind);
      cell.append(bold.has(index + ":" + column) ? el("strong", displayed) : displayed);
      if (column === statColumn) cell.classList.add("stat-name");
      if (["number", "percent", "decimal", "unknown"].includes(kind) && typeof value !== "string") cell.classList.add("numeric");
      if (kind === "unknown") {
        cell.classList.add("unclassified");
        cell.title = "Value type could not be determined from property metadata";
      }
      if (half.has(index + ":" + column)) {
        cell.classList.add("half-stat");
        cell.title = [cell.title, "Half stat"].filter(Boolean).join(" · ");
      }
    });
  });
  wrapper.append(node);
  return wrapper;
}

function list(values, className) {
  const node = el("ul", null, className);
  values.forEach(value => node.append(el("li", value)));
  return node;
}

function panel(title, subtitle, tone) {
  const node = el("section", null, "panel");
  const heading = el("header", null, ["panel-heading", tone].filter(Boolean).join(" "));
  heading.append(el("h3", title));
  if (subtitle) heading.append(el("p", subtitle, "muted"));
  node.append(heading);
  return node;
}

function renderResults(container, result, category) {
  container.replaceChildren(el("h2", result.title, "results-heading"));
  if (result.groups.some(group => group.half_stats?.length)) {
    container.append(el("p", "Red marks half stats.", "half-stat-key"));
  }
  const grid = el("div", null, "grid " + category);
  result.groups.forEach(group => {
    const node = panel(group.title, group.subtitle, group.tone);
    if (group.roster) node.append(list(group.roster, "roster"));
    node.append(table(group.headers, group.rows, {formats: group.formats, emphasis: group.emphasis, halfStats: group.half_stats,
      statColumn: group.headers.indexOf("Stat"), deck: category === "decks"}));
    grid.append(node);
  });
  container.append(grid);
  if (result.armories?.length) {
    const collections = el("div", null, "grid");
    result.armories.forEach(armory => {
      const members = (armory.members.length > 1 ? "Shared by " : "Applies to ") + armory.members.join(", ");
      const node = panel("Armory · " + armory.name, members);
      node.append(table(["Stat", `Value (CL ${armory.collection_level})`],
        armory.stats.map(stat => [stat.name, stat.value]),
        {formats: armory.stats.map(stat => ["text", stat.kind]), statColumn: 0}));
      collections.append(node);
    });
    container.append(collections);
  }
  if (result.note) container.append(el("p", result.note, "note"));
  if (result.warnings?.length) {
    const messages = [...new Set(result.warnings)];
    const details = el("details", null, "panel data-notes");
    details.append(el("summary", "Data notes (" + messages.length + ")"), list(messages));
    container.append(details);
  }
}

function renderReport(container, report) {
  container.replaceChildren();
  if (!report) {
    container.append(el("p", "The first update will compare against the current local files.", "muted"));
    return;
  }
  const summary = Object.entries(report.counts).map(([label, count]) => count + " " + label).join(" · ");
  const section = panel("Latest changelog", summary);
  const addedPreviews = el("div", null, "changes-actions");
  for (const [fileName, view, label] of [
    ["HeroTable_VisGen_Launch.json", "heroes", "Preview added heroes"],
    ["Herodex_Base.json", "decks", "Preview added decks"],
  ]) {
    const file = report.files.find(item => item.path.split("/").at(-1) === fileName);
    const newIds = file?.examples?.filter(row => row.status === "added").map(row => row.record) || [];
    if (!newIds.length || newIds.length > 20 || newIds.length !== file.records.added) continue;
    const button = el("button", label, "secondary");
    button.type = "button";
    button.addEventListener("click", () => {
      selections.set(view, {ids: newIds.join(", "), levels: [], layout: "simple"});
      show(view);
    });
    addedPreviews.append(button);
  }
  if (addedPreviews.childElementCount) section.append(addedPreviews);
  const rows = report.files.map(file => {
    const name = file.status[0].toUpperCase() + file.status.slice(1);
    if (!file.records) {
      return [name, file.path, file.status === "changed" ? "Previous snapshot unavailable for comparison." : "Entire file " + file.status];
    }
    const details = el("details");
    const counts = Object.entries(file.records).filter(([, count]) => count);
    const total = counts.reduce((sum, [, count]) => sum + count, 0);
    details.append(el("summary", counts.map(([key, count]) => count + " " + key).join(" · ") || "Changed file metadata"));
    if (total > file.examples.length) details.append(el("p", "Showing " + file.examples.length + " record examples.", "muted"));
    if (file.examples.length) {
      const entries = file.examples.map(example => {
        const fields = example.fields.map(field => {
          if (!field.entries?.length) return field.field + ": " + JSON.stringify(field.before) + " → " + JSON.stringify(field.after);
          const preview = field.entries.map(entry =>
            entry.entry + " (" + JSON.stringify(entry.before) + " → " + JSON.stringify(entry.after) + ")");
          const extra = field.entry_count > preview.length ? " · " + (field.entry_count - preview.length) + " more" : "";
          return field.field + ": " + preview.join(", ") + extra;
        });
        if (example.field_count > fields.length) fields.push((example.field_count - fields.length) + " more field changes");
        return [example.status, example.record, fields.length ? list(fields, "change-fields") : "—"];
      });
      details.append(table(["Change", "Record", "Field changes"], entries));
    }
    return [name, file.path, details];
  });
  if (rows.length) section.append(table(["Change", "File", "Record details"], rows));
  if (report.backup) section.append(el("p", "Previous snapshot saved in snapshot_history/" + report.backup, "note backup"));
  section.classList.add("changes");
  container.append(section);
}

function snapshotLabel() {
  const label = state.ready ? "Local snapshot available" : "No local snapshot";
  document.querySelector("#snapshot-status").textContent = state.lanPreview ? "Wi-Fi preview · " + label : label;
}

function updatesLocked() {
  return !(state.canUpdate ?? !state.lanPreview);
}

function refreshUpdates() {
  const form = content.querySelector("#update-form");
  const status = content.querySelector(".form-status");
  content.querySelector("#snapshot-path").textContent = state.path || "";
  renderReport(content.querySelector("#report"), state.report);
  const locked = updatesLocked();
  form.querySelector("button").disabled = locked || updateInProgress;
  if (locked) setStatus(status, "Start Studio with Start LAN Preview.cmd to run updates over Wi-Fi.");
  else if (updateInProgress) setStatus(status, "Downloading and comparing game files…");
}

function updates() {
  const form = content.querySelector("#update-form");
  const status = content.querySelector(".form-status");
  refreshUpdates();
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (updateInProgress || updatesLocked()) return;
    updateInProgress = true;
    const submit = form.querySelector("button");
    submit.disabled = true;
    setStatus(status, "Downloading and comparing game files…");
    let message = "Update complete.";
    let failed = false;
    try {
      state.report = await request("/api/update", {uri: form.elements.uri.value});
      state.ready = true;
      snapshotLabel();
    } catch (error) {
      message = error.message;
      failed = true;
    } finally {
      updateInProgress = false;
      if (activeView === "updates") {
        renderReport(content.querySelector("#report"), state.report);
        setStatus(content.querySelector(".form-status"), message, failed);
        content.querySelector("#update-form button").disabled = false;
      }
    }
  });
}

function extraction(view) {
  const config = views[view];
  const form = content.querySelector("#extract-form");
  const output = content.querySelector("#results");
  const status = content.querySelector(".form-status");
  const exportButton = content.querySelector("#export");
  const input = form.elements.ids;
  const picker = content.querySelector("#picker");
  const localeControl = content.querySelector("#locale");
  const saved = selections.get(view) || {ids: "", levels: config.levels || [], layout: "simple"};
  let rendered = null;
  let requestId = 0;
  content.querySelector("#view-title").textContent = config.title;
  content.querySelector("#view-description").textContent = config.description;
  content.querySelector("#ids-label span").textContent = config.label;
  input.placeholder = config.example;
  input.value = saved.ids;
  localeControl.value = locale;
  form.elements.layout.value = saved.layout;
  content.querySelector("#deck-layout").hidden = view !== "decks";
  content.querySelector("#levels").hidden = !config.levels;
  form.querySelectorAll("[name=levels]").forEach(box => { box.checked = saved.levels.includes(Number(box.value)); });
  const payload = () => ({category: view, ids: input.value, layout: form.elements.layout.value,
    levels: Array.from(form.querySelectorAll("[name=levels]:checked"), box => Number(box.value))});

  async function preview() {
    const selected = payload();
    selections.set(view, selected);
    if (!selected.ids.trim()) return;
    const id = ++requestId;
    exportButton.disabled = true;
    setStatus(status, "Reading local data…");
    try {
      const result = await request("/api/preview", selected);
      if (id !== requestId || !form.isConnected) return;
      rendered = result;
      renderResults(output, result, view);
      exportButton.disabled = false;
      setStatus(status, "");
    } catch (error) {
      if (id !== requestId || !form.isConnected) return;
      rendered = null;
      output.replaceChildren();
      setStatus(status, error.message, true);
    }
  }

  form.addEventListener("submit", event => { event.preventDefault(); preview(); });
  input.addEventListener("input", () => {
    requestId++;
    selections.set(view, payload());
    rendered = null;
    output.replaceChildren();
    exportButton.disabled = true;
    setStatus(status, "");
  });
  form.addEventListener("change", event => {
    if (event.target.name === "levels" || event.target.name === "layout") preview();
  });
  localeControl.addEventListener("change", () => {
    locale = localeControl.value;
    localStorage.setItem("gotc-preview-locale", locale);
    if (rendered) renderResults(output, rendered, view);
  });
  picker.addEventListener("change", () => {
    if (!picker.value) return;
    const ids = input.value.split(",").map(value => value.trim()).filter(Boolean);
    if (!ids.includes(picker.value)) ids.push(picker.value);
    input.value = ids.join(", ");
    picker.value = "";
    preview();
  });
  request("/api/options?category=" + encodeURIComponent(view)).then(({items}) => {
    if (!form.isConnected) return;
    items.reverse().forEach(item => {
      const id = typeof item === "string" ? item : item.id;
      const option = el("option", typeof item === "string" ? id : item.name + " · " + id);
      option.value = id;
      picker.append(option);
    });
    content.querySelector("#picker-label").hidden = !items.length;
  }).catch(() => { /* Manual IDs remain available. */ });
  if (saved.ids) preview();

  exportButton.addEventListener("click", async () => {
    const id = requestId;
    exportButton.disabled = true;
    setStatus(status, "Preparing the workbook…");
    try {
      const response = await request("/api/export", payload(), true);
      const filename = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "preview.xlsx";
      const url = URL.createObjectURL(await response.blob());
      const anchor = el("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (id === requestId) setStatus(status, "Downloaded " + filename + ".");
    } catch (error) {
      if (id === requestId) setStatus(status, error.message, true);
    } finally {
      if (id === requestId) exportButton.disabled = false;
    }
  });
}

function show(view) {
  activeView = view;
  content.dataset.view = view;
  navigation.querySelectorAll("[data-view]").forEach(button => {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const template = view === "updates" ? "#update-template" : view === "json" ? "#json-template" : "#extract-template";
  content.replaceChildren(document.querySelector(template).content.cloneNode(true));
  if (view === "updates") updates();
  else if (view === "json") showJsonViewer(content);
  else extraction(view);
}

navigation.addEventListener("click", event => {
  const button = event.target.closest("[data-view]");
  if (button && button.dataset.view !== activeView) show(button.dataset.view);
});
show("updates");
request("/api/status").then(result => {
  if (updateInProgress || state.report) {
    result.report = state.report || result.report;
    result.ready = state.ready || result.ready;
  }
  state = result;
  snapshotLabel();
  if (activeView === "updates") refreshUpdates();
}).catch(error => setStatus(document.querySelector("#snapshot-status"), error.message, true));

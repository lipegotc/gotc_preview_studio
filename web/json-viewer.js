"use strict";

function showJsonViewer(container) {
  const get = selector => container.querySelector(selector);
  const fileSelect = get("#json-file");
  const fileSearch = get("#json-file-search");
  const search = get("#json-search");
  const list = get("[data-json-records]");
  const phoneRecords = get("#json-record");
  const details = get("[data-json-detail]");
  const breadcrumb = get("[data-json-path]");
  const status = get("[data-json-status]");
  const fileLink = get("[data-json-full]");
  const recordPages = get("[data-json-record-pages]");
  const modes = container.querySelectorAll("[data-json-mode]");
  let files = [];
  let file = "";
  let path = [];
  let records = [];
  let recordOffset = 0;
  let mode = "readable";
  let searchTimer;
  let recordRequest = 0;
  let nodeRequest = 0;
  const back = [];
  const active = () => details.isConnected;
  const samePath = (left, right) => JSON.stringify(left) === JSON.stringify(right);

  function endpoint(action, parameters = {}) {
    return "/api/json/" + action + "?" + new URLSearchParams({file, ...parameters});
  }

  function button(label, action, className) {
    const node = el("button", label, className);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
  }

  function option(value, label) {
    const node = el("option", label);
    node.value = value;
    return node;
  }

  function label(key) {
    if (typeof key === "number") return "Entry " + (key + 1);
    return String(key).replace(/([a-z0-9])([A-Z])/g, "$1 $2").replaceAll("_", " ")
      .replace(/^./, letter => letter.toUpperCase());
  }

  function pager(target, {total, offset, limit}, load) {
    target.replaceChildren();
    if (total <= limit) return;
    const previous = button("Previous", () => load(Math.max(0, offset - limit)), "secondary");
    const next = button("Next", () => load(offset + limit), "secondary");
    previous.disabled = offset === 0;
    next.disabled = offset + limit >= total;
    target.append(previous, el("span", (offset + 1).toLocaleString(locale) + "–" +
      Math.min(total, offset + limit).toLocaleString(locale) + " of " + total.toLocaleString(locale), "muted"), next);
  }

  function updateFileOptions() {
    const query = fileSearch.value.trim().toLowerCase();
    const filtered = files.filter(name => name.toLowerCase().includes(query) && name !== file);
    fileSelect.replaceChildren(option(file, file || "Choose a JSON file"),
      ...filtered.map(name => option(name, name)));
    fileSelect.value = file;
    get("[data-json-file-count]").textContent = (filtered.length + Number(file.toLowerCase().includes(query) && !!file))
      .toLocaleString(locale) + " matching files";
  }

  function updatePath() {
    breadcrumb.replaceChildren();
    if (back.length) breadcrumb.append(button("Back to reference", returnToReference));
    breadcrumb.append(button(file, () => selectPath([])));
    path.forEach((key, index) => {
      breadcrumb.append(el("span", "/"), button(String(key), () => selectPath(path.slice(0, index + 1))));
    });
    modes.forEach(item => item.setAttribute("aria-pressed", item.dataset.jsonMode === mode));
  }

  function returnToReference() {
    const previous = back.pop();
    openFile(previous.file, previous.path, previous.search, previous.offset);
  }

  function follow(link) {
    back.push({file, path, search: search.value, offset: recordOffset});
    openFile(link.file, link.path || []);
  }

  function showRecords() {
    list.replaceChildren();
    phoneRecords.replaceChildren(option("", "Choose a record"));
    records.forEach((record, index) => {
      const current = samePath(path.slice(0, record.path.length), record.path);
      const node = button(record.title, () => selectPath(record.path), "json-record-button");
      node.setAttribute("aria-current", current ? "true" : "false");
      if (record.original !== record.title) node.append(el("small", record.original));
      list.append(node);
      const entry = option(String(index), record.title === record.original ? record.title : record.title + " · " + record.original);
      entry.selected = current;
      phoneRecords.append(entry);
    });
    phoneRecords.disabled = !records.length;
  }

  function valueNode(field) {
    const node = el("div", null, "json-value");
    node.append(el("code", field.original || (field.original === "" ? '""' : "-")));
    if (field.hint) node.append(el("small", field.hint, "muted"));
    if (field.nested) node.append(button("Open fields", () => selectPath(field.nested), "json-inline-action"));
    if (field.link) node.append(button(field.link.path ? "Open linked record" : "Open linked file",
      () => follow(field.link), "json-inline-action"));
    return node;
  }

  function showNode(record, offset) {
    details.replaceChildren(el("h2", record.title));
    if (record.recordLink) {
      const reference = el("div", null, "json-record-reference");
      reference.append(el("code", record.originalKey),
        button("Open matching record", () => follow(record.recordLink), "json-inline-action"),
        el("span", record.recordLink.file, "muted"));
      details.append(reference);
    }
    if (mode === "raw") {
      if (record.truncated) {
        const full = el("a", "Open complete record", "json-action");
        full.href = endpoint("raw", {path: JSON.stringify(path)});
        full.target = "_blank";
        full.rel = "noopener";
        details.append(el("p", "Showing the first part of this large record.", "note"), full);
      }
      details.append(el("pre", record.raw, "json-raw"));
      return;
    }
    if (!record.items.length) {
      details.append(el("p", "This object or list is empty.", "muted"));
      return;
    }
    if (record.columns) {
      const headers = ["Entry", ...record.columns.map(label)];
      const rows = record.items.map(item => [
        button("Entry " + (item.key + 1), () => selectPath([...path, item.key]), "json-inline-action"),
        ...item.cells.map(field => {
          if (!field) return "-";
          const node = valueNode(field);
          node.append(el("small", field.gameName || "-", "muted"));
          return node;
        }),
      ]);
      const wrapper = table(headers, rows);
      wrapper.classList.add("json-array");
      wrapper.querySelectorAll("tbody tr").forEach(row => {
        Array.from(row.cells).forEach((cell, column) => { cell.dataset.jsonColumn = headers[column]; });
      });
      details.append(wrapper);
    } else {
      const rows = record.items.map(field => [label(field.key), valueNode(field), field.gameName || "-"]);
      const wrapper = table(["Field", "Original value", "Game name"], rows);
      wrapper.classList.add("json-fields");
      details.append(wrapper);
    }
    const pages = el("div", null, "json-pages");
    pager(pages, {...record, offset}, loadNode);
    details.append(pages);
  }

  async function loadNode(offset = 0) {
    const id = ++nodeRequest;
    updatePath();
    details.replaceChildren(el("p", "Reading record…", "muted"));
    try {
      const record = await request(endpoint("node", {path: JSON.stringify(path), offset, raw: mode === "raw" ? "1" : "0"}));
      if (active() && id === nodeRequest) showNode(record, offset);
    } catch (error) {
      if (active() && id === nodeRequest) details.replaceChildren(el("p", error.message, "error"));
    }
  }

  function selectPath(selected) {
    path = selected;
    showRecords();
    loadNode();
  }

  async function loadRecords(offset = 0, selected) {
    const id = ++recordRequest;
    nodeRequest++;
    recordOffset = offset;
    get("[data-json-count]").textContent = "Searching records…";
    try {
      const page = await request(endpoint("records", {q: search.value, offset}));
      if (!active() || id !== recordRequest) return;
      records = page.items;
      get("[data-json-count]").textContent = page.total.toLocaleString(locale) +
        (search.value.trim() ? " matching records" : " records");
      pager(recordPages, page, loadRecords);
      if (!records.length && search.value.trim() && selected === undefined) {
        path = page.collection;
        showRecords();
        updatePath();
        details.replaceChildren(el("p", "No records match your search.", "muted"));
        return;
      }
      selectPath(selected ?? records[0]?.path ?? page.collection);
    } catch (error) {
      if (active() && id === recordRequest) {
        records = [];
        showRecords();
        recordPages.replaceChildren();
        get("[data-json-count]").textContent = "";
        details.replaceChildren(el("p", error.message, "error"));
      }
    }
  }

  function openFile(selected, target, query = "", offset = 0) {
    clearTimeout(searchTimer);
    file = selected;
    search.value = query;
    path = target || [];
    records = [];
    mode = "readable";
    status.textContent = "";
    fileLink.href = endpoint("raw");
    fileLink.hidden = false;
    updateFileOptions();
    showRecords();
    recordPages.replaceChildren();
    updatePath();
    details.replaceChildren(el("p", "Reading file…", "muted"));
    loadRecords(offset, target);
  }

  fileSearch.addEventListener("input", updateFileOptions);
  fileSelect.addEventListener("change", () => {
    if (fileSelect.value) openFile(fileSelect.value);
  });
  search.addEventListener("input", () => {
    if (!file) return;
    clearTimeout(searchTimer);
    recordRequest++;
    nodeRequest++;
    searchTimer = setTimeout(() => { if (active()) loadRecords(); }, 250);
  });
  phoneRecords.addEventListener("change", () => {
    if (phoneRecords.value !== "") selectPath(records[Number(phoneRecords.value)].path);
  });
  modes.forEach(item => item.addEventListener("click", () => {
    if (file) { mode = item.dataset.jsonMode; loadNode(); }
  }));

  request(endpoint("files")).then(result => {
    if (!active()) return;
    files = result.items;
    if (!files.length) {
      setStatus(status, "No downloaded JSON files. Load a game snapshot in Updates first.");
      return;
    }
    openFile(files.find(name => name === "AnnuitiesTable.json") || files[0]);
  }).catch(error => { if (active()) setStatus(status, error.message, true); });
}

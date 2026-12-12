"""Download, compare, and activate game data snapshots."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from urllib.error import URLError
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from catalog import CORE_TABLES, code, localization, read_json


LOCALIZATION = ("enUS.txt", "Deltas_enUS.txt")
MISSING = object()


def manifest_uri(value):
    parts = urlsplit(value.strip().strip("\"'"))
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("Enter a full HTTP or HTTPS database folder URI or StaticData.json URI.")
    path = parts.path.rstrip("/")
    if not path.casefold().endswith("/staticdata.json"):
        path += "/StaticData.json"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def safe_reference(value):
    value = unquote(value)
    path = PurePosixPath(value)
    if (not path.parts or path.is_absolute() or ".." in path.parts or
            any(not re.fullmatch(r"[\w .()+-]+", part) or part.endswith((" ", "."))
                or Path(part).is_reserved() for part in path.parts)):
        raise ValueError(f"Unsafe manifest file path: {value}")
    return path.as_posix()


def assets(manifest):
    groups = manifest.get("resourceGroups")
    if not isinstance(groups, dict):
        raise ValueError("The downloaded manifest has no resourceGroups object.")
    files = {}
    for group in groups.values():
        if not isinstance(group, dict):
            continue
        for entry in group.get("files", []):
            name = entry.get("path", "")
            if name.casefold().endswith(".json") or PurePosixPath(name).name in LOCALIZATION:
                reference = safe_reference(name)
                key = reference.casefold()
                if key in files and files[key] != (reference, entry):
                    raise ValueError(f"Conflicting manifest entries for {reference}.")
                files[key] = (reference, entry)
    known = {PurePosixPath(path).name.casefold() for path, _ in files.values()}
    for name in LOCALIZATION:
        if name.casefold() not in known:
            files[name.casefold()] = (name, {})
    return list(files.values())


def get(url, limit):
    try:
        request = Request(url, headers={"User-Agent": "GOTC-Preview-Studio/1.0", "Accept-Encoding": "identity"})
        with urlopen(request, timeout=45) as response:
            body = response.read(limit + 1)
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"Download failed for {PurePosixPath(urlsplit(url).path).name}: {type(exc).__name__}"
                         + (f" (HTTP {exc.code})" if hasattr(exc, "code") else "")) from exc
    if len(body) > limit:
        raise ValueError("A download exceeded the expected file size.")
    return body


def fetch_asset(uri, reference, metadata, destination, active):
    base = urlsplit(uri)
    url = urljoin(urlunsplit((base.scheme, base.netloc, base.path, "", "")), quote(reference, safe="/"))
    if base.query:
        url += "?" + base.query
    size = metadata.get("size")
    digest = metadata.get("sha") or ""
    expects_sha = bool(re.fullmatch(r"[A-Fa-f0-9]{64}", digest))
    body = None
    existing = active / reference
    if expects_sha and existing.is_file() and (size is None or existing.stat().st_size == int(size)):
        cached = existing.read_bytes()
        if hashlib.sha256(cached).hexdigest().casefold() == digest.casefold():
            body = cached
    if body is None:
        body = get(url, max(int(size or 0), 32 * 1024 * 1024))
    if size is not None and len(body) != int(size):
        raise ValueError(f"File size mismatch for {reference}.")
    if expects_sha and hashlib.sha256(body).hexdigest().casefold() != digest.casefold():
        raise ValueError(f"Checksum mismatch for {reference}.")
    if reference.casefold().endswith(".json"):
        json.loads(body)
    path = destination / reference
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def concise(value):
    if value is MISSING:
        return "(missing)"
    if isinstance(value, list):
        return {"count": len(value), "last": value[-1] if value else None}
    text = json.dumps(value, ensure_ascii=False)
    return value if len(text) <= 220 else text[:217] + "..."


def field_change(name, before, after):
    change = {"field": name, "before": concise(before), "after": concise(after)}
    if isinstance(before, list) and isinstance(after, list):
        positions = []
        count = 0
        for index in range(max(len(before), len(after))):
            left = before[index] if index < len(before) else MISSING
            right = after[index] if index < len(after) else MISSING
            if left != right:
                count += 1
                if len(positions) < 20:
                    positions.append({"entry": index + 1, "before": concise(left), "after": concise(right)})
        change["entry_count"] = count
        change["entries"] = positions
    return change


def field_changes(before, after, path=""):
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = f"{path}.{key}" if path else key
            yield from field_changes(before.get(key, MISSING), after.get(key, MISSING), child)
    elif isinstance(before, list) and isinstance(after, list) and any(isinstance(item, dict) for item in before + after):
        for index in range(max(len(before), len(after))):
            yield from field_changes(
                before[index] if index < len(before) else MISSING,
                after[index] if index < len(after) else MISSING,
                f"{path}[{index + 1}]",
            )
    else:
        yield field_change(path or "Value", before, after)


def manifest_rows(document):
    rows = {key: value for key, value in document.items() if key != "resourceGroups"}
    for group, value in document.get("resourceGroups", {}).items():
        if not isinstance(value, dict):
            rows[f"resourceGroups.{group}"] = value
            continue
        rows[f"resourceGroups.{group}"] = {key: item for key, item in value.items() if key != "files"}
        for index, item in enumerate(value.get("files", []), 1):
            name = item.get("path", index) if isinstance(item, dict) else index
            rows[f"{group} / {name}"] = item
    return rows


def row_changes(old, new):
    def keyed(doc):
        if isinstance(doc, dict):
            return doc
        if isinstance(doc, list):
            return {str((row.get("DID") or {}).get("ID") or f"[{index}]") if isinstance(row, dict)
                    and isinstance(row.get("DID"), dict) else f"[{index}]": row
                    for index, row in enumerate(doc, 1)}
        return {"Document": doc}

    if isinstance(old, dict) and isinstance(new, dict) and old.keys() == new.keys() and len(old) == 1:
        key = next(iter(old))
        if isinstance(old[key], (dict, list)) and isinstance(new[key], type(old[key])):
            old, new = old[key], new[key]
    before, after = keyed(old), keyed(new)
    counts = {"added": 0, "removed": 0, "changed": 0}
    examples = []
    for key in before.keys() | after.keys():
        left, right = before.get(key, MISSING), after.get(key, MISSING)
        if left == right:
            continue
        state = "added" if left is MISSING else "removed" if right is MISSING else "changed"
        counts[state] += 1
        row = left if right is MISSING else right
        name = code(row) if isinstance(row, dict) and isinstance(row.get("DID"), dict) else key
        fields = []
        field_count = 0
        for field_count, field in enumerate(field_changes(left, right), 1):
            if len(fields) < 40:
                fields.append(field)
        examples.append({"record": name or key, "status": state, "fields": fields, "field_count": field_count})
    examples.sort(key=lambda row: (row["status"], row["record"].casefold()))
    return counts, examples[:500]


def changed_details(left, right, before=MISSING, after=MISSING):
    if right.suffix.casefold() == ".json":
        if before is MISSING:
            before, after = read_json(left), read_json(right)
        if right.name.casefold() == "staticdata.json":
            before, after = manifest_rows(before), manifest_rows(after)
    else:
        try:
            before, after = localization(left), localization(right)
        except UnicodeError:
            before = after = {}
        if before == after:
            before = {"Text lines": left.read_text(encoding="utf-8-sig", errors="replace").splitlines()}
            after = {"Text lines": right.read_text(encoding="utf-8-sig", errors="replace").splitlines()}
    counts, examples = row_changes(before, after)
    return {"records": counts, "examples": examples}


def report_details(report, history, active):
    backup = report.get("backup")
    if not backup or not re.fullmatch(r"\d{8}T\d{6}\.\d{6}Z-previous", backup):
        return report
    previous = history / backup
    for change in report["files"]:
        if change["status"] != "changed" or change.get("records"):
            continue
        try:
            path = safe_reference(change["path"])
            left, right = previous / path, active / path
            if left.is_file() and right.is_file():
                change.update(changed_details(left, right))
        except (ValueError, OSError):
            continue
    return report


def compare(active, incoming):
    def inventory(root):
        return {path.relative_to(root).as_posix().casefold(): path for path in root.rglob("*")
                if path.is_file() and (path.suffix.casefold() == ".json" or path.name in LOCALIZATION)}

    old, new = inventory(active), inventory(incoming)
    home = incoming if not active.is_dir() else active
    counts = dict.fromkeys(("added", "removed", "changed", "unchanged"), 0)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key), new.get(key)
        details = {}
        if left is None:
            state = "added"
        elif right is None:
            state = "removed"
        elif left.read_bytes() == right.read_bytes():
            state = "unchanged"
        elif right.suffix.casefold() == ".json":
            before, after = read_json(left), read_json(right)
            state = "unchanged" if before == after else "changed"
            if state == "changed":
                details = changed_details(left, right, before, after)
        else:
            state = "changed"
            details = changed_details(left, right)
        counts[state] += 1
        if state != "unchanged":
            path = right.relative_to(incoming) if right else left.relative_to(home)
            changes.append({"path": path.as_posix(), "status": state, **details})
    return {"counts": counts, "files": changes}


@contextmanager
def update_lock(history):
    history.mkdir(parents=True, exist_ok=True)
    with (history / ".update.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Another Studio window is already updating this snapshot.") from error
        yield


def update(active, history, uri):
    uri = manifest_uri(uri)
    with update_lock(history):
        return update_snapshot(active, history, uri)


def update_snapshot(active, history, uri):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = history / f"{stamp}-previous"
    log = history / f"{stamp}.json"
    with tempfile.TemporaryDirectory(prefix="download-", dir=history) as workspace:
        stage = Path(workspace) / "snapshot"
        stage.mkdir()
        manifest_bytes = get(uri, 32 * 1024 * 1024)
        manifest = json.loads(manifest_bytes)
        if not isinstance(manifest, dict):
            raise ValueError("The downloaded manifest is not a JSON object.")
        files = assets(manifest)
        filenames = {PurePosixPath(reference).name.casefold() for reference, _ in files}
        missing = sorted(table for table in CORE_TABLES if f"{table}.json".casefold() not in filenames)
        if missing:
            raise ValueError("The update is missing required preview tables: " + ", ".join(missing))
        (stage / "StaticData.json").write_bytes(manifest_bytes)
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(fetch_asset, uri, path, metadata, stage, active) for path, metadata in files]
            for job in jobs:
                job.result()
        report = compare(active, stage)
        report.update({"timestamp": stamp, "backup": backup.name if active.is_dir() else None})
        saved_log = Path(workspace) / "changelog.json"
        saved_log.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if active.is_dir():
            active.rename(backup)
        try:
            stage.rename(active)
            saved_log.replace(log)
        except OSError:
            if active.is_dir():
                active.rename(stage)
            if backup.is_dir():
                backup.rename(active)
            raise
    return report

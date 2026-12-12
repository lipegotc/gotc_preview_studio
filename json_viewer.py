"""Browse the JSON files in a Studio snapshot and resolve their references."""

from dataclasses import dataclass
import json
import re

from catalog import read_json


PAGE_SIZE = 40
RAW_LIMIT = 120_000
NAME_FIELDS = ("FriendlyName", "DisplayName", "AnnuityName", "Name", "DisplayNameToken",
               "CollectionName", "Title", "NameToken", "LocalizedName")


def children(value):
    if isinstance(value, dict):
        return value.items()
    if isinstance(value, list):
        return enumerate(value)
    return ()


def collections(value):
    return isinstance(value, (dict, list))


def identity(value):
    did = value.get("DID") if isinstance(value, dict) else None
    return did if isinstance(did, dict) else {}


def original(value):
    if collections(value):
        return f"{len(value):,} " + ("entries" if isinstance(value, list) else "fields")
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Target:
    file: str
    path: tuple
    identifier: str
    name: str
    label: str | None
    size: int

    def link(self):
        return {"file": self.file, "path": self.path}

    def rank(self):
        return (bool(self.label), -len(self.path), self.size)


class JsonViewer:
    def __init__(self, root, labels):
        root = root.resolve()
        files = (path for path in root.rglob("*") if path.is_file() and path.suffix.casefold() == ".json")
        self.files = {file.relative_to(root).as_posix(): file for file in files if file.resolve().is_relative_to(root)}
        self.labels = labels
        self.document_name = None
        self.document = None
        self.search_key = None
        self.search_rows = None
        self.by_id = None
        self.by_name = None
        self.files_by_name = {}
        for name in self.files:
            basename = name.rsplit("/", 1)[-1].casefold()
            self.files_by_name[basename] = name if basename not in self.files_by_name else None

    def path(self, name):
        if name not in self.files:
            raise ValueError("Choose a JSON file from the downloaded snapshot.")
        return self.files[name]

    def load(self, name):
        if name != self.document_name:
            self.document, self.document_name = read_json(self.path(name)), name
            self.search_key = self.search_rows = None
        return self.document

    def get(self, name, path):
        value = self.load(name)
        for part in path:
            if isinstance(part, str) and isinstance(value, dict) and part in value:
                value = value[part]
            elif type(part) is int and isinstance(value, list) and 0 <= part < len(value):
                value = value[part]
            else:
                raise ValueError("This record is no longer in the selected JSON file.")
        return value

    def localized(self, value):
        if isinstance(value, str):
            label = self.labels.get(value.upper())
            if label:
                return re.sub(r"<[^>]+>", "", label).strip() or None
        return None

    def label(self, value):
        if isinstance(value, dict):
            for field in NAME_FIELDS:
                if label := self.localized(value.get(field)):
                    return label
        return self.localized(value)

    def record_details(self, file, path, value, key):
        did = identity(value)
        label = self.label(value)
        link = None
        source = did or (key if isinstance(key, str) else None)
        if not label and source is not None:
            label, link = self.reference(source, file, path, {}, "Record ID")
            if link and link.get("file") == file and tuple(link.get("path") or ()) == tuple(path):
                link = None
        return {"title": label or did.get("Name") or str(key), "gameName": label, "recordLink": link,
                "originalKey": key}

    def records(self, name, search, offset):
        root = self.load(name)
        path = ()
        if isinstance(root, dict) and len(root) == 1:
            key, child = next(iter(root.items()))
            if collections(child):
                root, path = child, (key,)
        rows = children(root) if collections(root) else (("Document", root),)
        search = search.strip().casefold()
        cache_key = (name, search)
        if cache_key != self.search_key:
            def matching():
                for key, value in rows:
                    did = identity(value)
                    record_path = (*path, key) if collections(root) else ()
                    info = self.record_details(name, record_path, value, key)
                    label = f"Entry {key + 1}" if type(key) is int and not info["gameName"] and not did else info["title"]
                    if search and not any(search in str(field).casefold() for field in (key, label, did.get("Name", ""))):
                        if search not in json.dumps(value, ensure_ascii=False).casefold():
                            continue
                    yield {"title": label, "original": did.get("Name") or str(key), "path": record_path}

            self.search_rows = list(matching())
            self.search_key = cache_key
        return self.page(self.search_rows, offset) | {"collection": path}

    @staticmethod
    def page(rows, offset):
        return {"items": rows[offset:offset + PAGE_SIZE], "total": len(rows), "offset": offset, "limit": PAGE_SIZE}

    def index(self):
        if self.by_id is not None:
            return
        by_id, by_name = {}, {}

        def walk(value, file, path):
            did = identity(value)
            token = did.get("Name")
            identifier = did.get("ID")
            if isinstance(value, dict) and not did and len(value) > 2 and {"ID", "Name"} <= value.keys():
                token, identifier = value["Name"], value["ID"]
            if isinstance(value, dict) and not did and identifier is None and path and isinstance(path[-1], str):
                key = path[-1]
                if re.fullmatch(r"-?\d{10,}", key) and self.label(value):
                    token, identifier = key, key
            if isinstance(token, str) and isinstance(identifier, (str, int)):
                identifier = str(identifier)
                candidate = Target(file, path, identifier, token, self.label(value), len(value))
                former = by_id.get(identifier)
                if former is None or candidate.rank() > former.rank():
                    by_id[identifier] = candidate
                token = token.casefold()
                by_name[token] = identifier if by_name.get(token, identifier) == identifier else None
            for key, child in children(value):
                if collections(child):
                    walk(child, file, (*path, key))

        for file, location in self.files.items():
            try:
                value = self.document if file == self.document_name else read_json(location)
                walk(value, file, ())
            except (OSError, ValueError, RecursionError):
                continue
        self.by_id, self.by_name = by_id, by_name

    def reference(self, value, file, parent, owner, key):
        label = self.localized(value)
        if isinstance(value, dict):
            if "Name" not in value or "ID" not in value:
                return label, None
            token, identifier = value.get("Name"), str(value.get("ID"))
            if not isinstance(token, str):
                return label, None
        elif isinstance(value, (str, int)) and not isinstance(value, bool):
            token, identifier = str(value), str(value)
            if re.fullmatch(r"-?\d{1,9}", token) and not re.search(r"^id$|(?:ID|Id|DID|_id)$", str(key)):
                return label, None
        else:
            return label, None
        if token.casefold().endswith(".json"):
            named = token.replace("\\", "/")
            linked = named if named in self.files else self.files_by_name.get(named.rsplit("/", 1)[-1].casefold())
            return label, {"file": linked} if linked else None
        if label or not token or len(token) > 256:
            return label, None
        if identifier == str(owner.get("ID")) or token.casefold() == str(owner.get("Name", "")).casefold():
            return self.label(self.get(file, parent)), None
        self.index()
        target = self.by_id.get(identifier) or self.by_id.get(self.by_name.get(token.casefold()))
        if not target:
            return None, None
        return target.label, target.link()

    def field(self, file, parent, owner, key, value):
        label, link = self.reference(value, file, parent, owner, key)
        if not (label or link) and isinstance(key, str) and re.fullmatch(r"-?\d{10,}", key):
            label, link = self.reference(key, file, parent, owner, key)
        did_ref = isinstance(value, dict) and isinstance(value.get("Name"), str) and isinstance(value.get("ID"), (str, int))
        text = f"{value['Name']} · {value['ID']}" if did_ref else original(value)
        hint = None
        if file.rsplit("/", 1)[-1].casefold() == "annuitiesTable.json".lower() and key == "Interval" and owner.get("ID"):
            if re.fullmatch(r"\d{1,10}", text):
                seconds = int(text)
                for divisor, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
                    if seconds >= divisor and seconds % divisor == 0:
                        count = seconds // divisor
                        hint = f"{count:,} {unit}" + ("s" if count != 1 else "")
                        break
        return {"key": key, "original": text, "gameName": label, "link": link,
                "nested": [*parent, key] if collections(value) and value else None, "hint": hint}

    def node(self, name, path, offset, raw=False):
        value = self.get(name, path)
        info = self.record_details(name, path, value, path[-1] if path else name)
        if raw:
            text = json.dumps(value, ensure_ascii=False, indent=2)
            return info | {"raw": text[:RAW_LIMIT], "truncated": len(text) > RAW_LIMIT}
        owner = identity(value)
        rows = children(value) if collections(value) else (("Value", value),)
        # Resolve only the visible page, keeping large lists and lookups responsive.
        rows = list(rows)
        visible = rows[offset:offset + PAGE_SIZE]
        if isinstance(value, list) and visible and all(isinstance(item, dict) for _, item in visible):
            columns = list(dict.fromkeys(key for _, item in visible for key in item))
            if 0 < len(columns) <= 8:
                fields = [{
                    "key": key,
                    "cells": [self.field(name, (*path, key), identity(item), column, item[column])
                              if column in item else None for column in columns],
                } for key, item in visible]
                return info | {"columns": columns, "items": fields, "total": len(rows),
                               "offset": offset, "limit": PAGE_SIZE}
        fields = [self.field(name, path, owner, key, item) for key, item in visible]
        return info | {"items": fields, "total": len(rows), "offset": offset, "limit": PAGE_SIZE}

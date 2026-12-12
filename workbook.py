"""Write numeric preview workbooks for Excel and Google Sheets import."""

from io import BytesIO
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


BANDS = {"heroic": "EAE2F5", "mythic": "F9E6CB"}
FORMATS = {"percent": "0.00%", "decimal": "#,##0.000", "number": "#,##0.000", "unknown": "0.########"}
HALF_STAT_COLOR = "A52B38"


def export(result, category):
    wb = Workbook()
    ws = wb.active
    ws.title = {"gear": "Gear", "trinkets": "Trinkets", "dragon": "Dragon gear",
                "heroes": "Heroes", "decks": "Hero decks"}[category]
    ws.sheet_view.showGridLines = False
    widths = {}

    def cell(row, col, value, *, bold=False, fill=None, kind="text", title=False, half_stat=False):
        target = ws.cell(row, col, value)
        if isinstance(value, str):
            target.data_type = "s"
        target.font = Font(name="Arial", size=14 if title else 10, bold=bold,
                           color=HALF_STAT_COLOR if half_stat else "202B2D")
        target.alignment = Alignment(vertical="center", wrap_text=False)
        if fill:
            target.fill = PatternFill("solid", fgColor=fill)
        if isinstance(value, (int, float)) and kind in FORMATS:
            target.number_format = "#,##0" if kind == "number" and isinstance(value, int) else FORMATS[kind]
        length = len(str(value)) if value is not None else 0
        widths[col] = max(widths.get(col, 10), length + 3, 13 if kind != "text" else 0)
        ws.row_dimensions[row].height = 20 if title else 15

    def band(row, col, length, value, fill, *, title=False):
        if length > 1:
            ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + length - 1)
        old_width = widths.get(col, 10)
        cell(row, col, value, bold=True, fill=fill, title=title)
        widths[col] = old_width

    groups = result["groups"]
    per_row = 3 if category in {"gear", "dragon"} else 2
    total_width = max(sum(len(group["headers"]) + 1 for group in groups[start:start + per_row]) - 1
                      for start in range(0, len(groups), per_row))
    band(1, 1, total_width, result["title"], "CFE8DF", title=True)
    row = 3
    for start in range(0, len(groups), per_row):
        col = 1
        next_row = row
        for group in groups[start:start + per_row]:
            headers = group["headers"]
            tone = BANDS.get(group.get("tone"), "E0EFE9")
            title = group["title"]
            subtitle = group.get("subtitle")
            band(row, col, len(headers), title, tone)
            cursor = row + 1
            if subtitle:
                band(cursor, col, len(headers), subtitle, tone)
                cursor += 1
            if group.get("roster"):
                for hero in group["roster"]:
                    band(cursor, col, len(headers), hero, tone)
                    cursor += 1
            for column, header in enumerate(headers, col):
                cell(cursor, column, header, bold=True, fill="EAF0F2")
            emphasized = {tuple(position) for position in group.get("emphasis", [])}
            half_stats = {tuple(position) for position in group.get("half_stats", [])}
            for index, values in enumerate(group["rows"]):
                for offset, (value, kind) in enumerate(zip(values, group["formats"][index], strict=True)):
                    position = (index, offset)
                    cell(cursor + index + 1, col + offset, value, bold=position in emphasized, kind=kind,
                         half_stat=position in half_stats)
            next_row = max(next_row, cursor + len(group["rows"]) + 2)
            col += len(headers) + 1
        row = next_row
    for armory in result.get("armories", []):
        band(row, 1, min(total_width, 4), "Armory · " + armory["name"], "E0EFE9")
        row += 1
        band(row, 1, min(total_width, 4), "Applies to " + ", ".join(armory["members"]), "F2F7F4")
        row += 1
        cell(row, 1, "Stat", bold=True, fill="EAF0F2")
        cell(row, 2, f"Value (CL {armory['collection_level']})", bold=True, fill="EAF0F2")
        row += 1
        for stat in armory["stats"]:
            cell(row, 1, stat["name"])
            cell(row, 2, stat["value"], kind=stat["kind"])
            row += 1
        row += 1
    if any(group.get("half_stats") for group in groups):
        band(row, 1, total_width, "Red marks half stats.", "F2F7F4")
        row += 1
    if result.get("note"):
        band(row, 1, total_width, result["note"], "EAF0F2")
    for col in range(1, total_width + 1):
        ws.column_dimensions[get_column_letter(col)].width = widths.get(col, 3)
    ws.freeze_panes = "A3"
    if result.get("warnings"):
        notes = wb.create_sheet("Data notes")
        notes.append(["Data notes"])
        notes["A1"].font = Font(name="Arial", size=14, bold=True)
        for warning in dict.fromkeys(result["warnings"]):
            notes.append([warning])
            notes.cell(notes.max_row, 1).data_type = "s"
            notes.cell(notes.max_row, 1).font = Font(name="Arial", size=10)
        notes.column_dimensions["A"].width = min(150, max(len(row[0].value) for row in notes.rows) + 4)
    output = BytesIO()
    wb.save(output)
    filename = re.sub(r"[^A-Za-z0-9_-]+", "-", result["title"]).strip("-")[:75]
    return (filename or category) + ".xlsx", output.getvalue()

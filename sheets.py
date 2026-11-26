"""Append each extraction to the shared master Google Sheet (tabs and headers are created on first save)."""

import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread

from extractor import Extraction

KITCHEN_HEADERS = [
    "ID", "Added on", "Kitchen", "Cook / owner", "Phone numbers", "Emails",
    "Address", "Social / website", "Other details", "Dishes", "Image(s)",
]
MENU_HEADERS = [
    "Kitchen ID", "Kitchen", "Phone", "Category", "Dish", "Portion", "Price", "Price (as written)", "Added on",
]

# Streamlit Cloud runs on UTC; timestamps should read in Indian time.
TIMEZONE = ZoneInfo("Asia/Kolkata")

# Several people can save at the same moment; Streamlit runs each session in its own thread.
_lock = threading.Lock()


class SaveError(Exception):
    pass


class MasterSheet:
    def __init__(self, credentials: dict, sheet_id: str):
        try:
            self._sheet = gspread.service_account_from_dict(credentials).open_by_key(sheet_id)
        except gspread.exceptions.SpreadsheetNotFound as e:
            raise SaveError(f"Can't open the sheet. Share it with {credentials.get('client_email')} as Editor.") from e

    @property
    def url(self) -> str:
        return self._sheet.url

    def _tab(self, title: str, headers: list[str]) -> gspread.Worksheet:
        try:
            return self._sheet.worksheet(title)
        except gspread.exceptions.WorksheetNotFound:
            pass
        # Reuse the blank "Sheet1" a new spreadsheet comes with instead of leaving it lying around.
        tabs = self._sheet.worksheets()
        if len(tabs) == 1 and not any(any(row) for row in tabs[0].get_all_values()):
            ws = tabs[0]
            ws.update_title(title)
        else:
            ws = self._sheet.add_worksheet(title, rows=1000, cols=len(headers))
        ws.append_row(headers)
        ws.format("1:1", {"textFormat": {"bold": True}, "backgroundColor": {"red": 0.95, "green": 0.85, "blue": 0.8}})
        ws.freeze(rows=1)
        return ws

    def append(self, data: Extraction, image_names: list[str]) -> str:
        """Add one kitchen and its dishes. Returns the new kitchen ID."""
        try:
            with _lock:
                kitchens = self._tab("Kitchens", KITCHEN_HEADERS)
                menu = self._tab("Menu", MENU_HEADERS)

                kitchen_id = f"K{len(kitchens.col_values(1)):03d}"  # header is row 1, so the first kitchen is K001
                added_on = datetime.now(TIMEZONE).strftime("%Y-%m-%d %H:%M")
                name = data.business_name or data.cook_name or "(no name)"
                phone = data.phone_numbers[0] if data.phone_numbers else ""

                # RAW so a phone number like +91 98765 43210 is stored as text, not read as a formula.
                kitchens.append_row([
                    kitchen_id, added_on, name, data.cook_name or "", ", ".join(data.phone_numbers),
                    ", ".join(data.emails), data.address or "", ", ".join(data.social_handles),
                    "\n".join(f"{d.label}: {d.value}" for d in data.other_details),
                    len(data.menu_items), ", ".join(image_names),
                ], value_input_option="RAW")
                if data.menu_items:
                    menu.append_rows([
                        [kitchen_id, name, phone, m.category or "", m.name, m.portion or "",
                         m.price if m.price is not None else "", m.price_text or "", added_on]
                        for m in data.menu_items
                    ], value_input_option="RAW")
                return kitchen_id
        except gspread.exceptions.APIError as e:
            raise SaveError(f"Google Sheets error: {e}") from e

    def kitchen_count(self) -> int:
        try:
            return max(len(self._sheet.worksheet("Kitchens").col_values(1)) - 1, 0)
        except gspread.exceptions.WorksheetNotFound:
            return 0

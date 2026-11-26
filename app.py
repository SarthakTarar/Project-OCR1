"""Streamlit page: upload menu/profile images, review and correct the extracted data, add it to the master Google Sheet."""

import hmac
import os

import streamlit as st

from extractor import Detail, Extraction, ExtractionError, MenuItem, extract
from sheets import MasterSheet, SaveError

st.set_page_config(page_title="Khana Khazana – Menu Extractor", page_icon="🍛", layout="wide")


def secret(name: str) -> str | None:
    try:
        return st.secrets.get(name) or os.environ.get(name)
    except FileNotFoundError:  # no secrets.toml locally
        return os.environ.get(name)


def check_password() -> bool:
    """Shared team password (APP_PASSWORD) so only the team can use the page."""
    password = secret("APP_PASSWORD")
    if not password or st.session_state.get("authed"):
        return True
    entered = st.text_input("Team password", type="password")
    if entered and hmac.compare_digest(entered, password):
        st.session_state.authed = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False


@st.cache_resource
def master_sheet() -> MasterSheet:
    return MasterSheet(dict(st.secrets["gcp_service_account"]), st.secrets["SHEET_ID"])


def split_list(text: str) -> list[str]:
    return [x.strip() for x in text.split(",") if x.strip()]


def blank_to_none(value) -> str | None:
    return str(value).strip() if value is not None and str(value).strip() else None


st.title("🍛 Menu & Profile Extractor")
st.caption("Upload photos of a home-cook menu or profile, check what was read, and add it to the shared Google Sheet.")

if not check_password():
    st.stop()

try:
    sheet = master_sheet()
except (KeyError, FileNotFoundError):
    st.error("Google Sheet settings are missing from .streamlit/secrets.toml (see README).")
    st.stop()
except SaveError as e:
    st.error(str(e))
    st.stop()

gemini_key = secret("GEMINI_API_KEY")

with st.sidebar:
    st.subheader("Master sheet")
    st.link_button("📊 Open Google Sheet", sheet.url)
    st.write(f"{sheet.kitchen_count()} kitchen(s) saved so far")
    st.caption("To get an Excel copy: in the sheet, File → Download → Microsoft Excel.")
    st.caption(f"Reading images with: {'Gemini (cloud)' if gemini_key else 'Ollama (this PC)'}")

files = st.file_uploader(
    "Images (several pages of the same menu can go together)",
    type=["jpg", "jpeg", "png", "webp"],
    accept_multiple_files=True,
)

if files:
    cols = st.columns(min(len(files), 4))
    for i, f in enumerate(files):
        cols[i % len(cols)].image(f, caption=f.name, width="stretch")

if files and st.button("Extract", type="primary"):
    with st.spinner("Reading the image(s)…" if gemini_key else "Reading the image(s) on this PC… this can take a few minutes"):
        try:
            st.session_state.result = extract([f.getvalue() for f in files], gemini_api_key=gemini_key)
        except ExtractionError as e:
            st.error(str(e))
            st.stop()
    st.session_state.image_names = [f.name for f in files]
    st.session_state.saved_as = None

data: Extraction | None = st.session_state.get("result")
if data:
    st.divider()
    st.subheader("Check and correct, then save")

    left, right = st.columns([3, 2])
    with right:
        business = st.text_input("Kitchen / business name", data.business_name or "")
        cook = st.text_input("Cook / owner", data.cook_name or "")
        phones = st.text_input("Phone numbers (comma separated)", ", ".join(data.phone_numbers))
        emails = st.text_input("Emails", ", ".join(data.emails))
        address = st.text_input("Address", data.address or "")
        social = st.text_input("Social / website", ", ".join(data.social_handles))
        details = st.data_editor(
            [{"Label": d.label, "Value": d.value} for d in data.other_details] or [{"Label": "", "Value": ""}],
            num_rows="dynamic", width="stretch", hide_index=True,
        )
    with left:
        menu = st.data_editor(
            [
                {"Category": m.category, "Dish": m.name, "Portion": m.portion, "Price": m.price, "As written": m.price_text}
                for m in data.menu_items
            ] or [{"Category": "", "Dish": "", "Portion": "", "Price": None, "As written": ""}],
            column_config={"Price": st.column_config.NumberColumn(min_value=0)},
            num_rows="dynamic", width="stretch", hide_index=True,
        )
        st.caption(f"{len(data.menu_items)} dishes found. Click a cell to fix it; add or delete rows at the bottom.")

    if st.session_state.get("saved_as"):
        st.success(f"Saved as kitchen {st.session_state.saved_as}. Upload the next one!")
    elif st.button("💾 Save to Google Sheet", type="primary"):
        corrected = Extraction(
            business_name=blank_to_none(business),
            cook_name=blank_to_none(cook),
            phone_numbers=split_list(phones),
            emails=split_list(emails),
            address=blank_to_none(address),
            social_handles=split_list(social),
            other_details=[
                Detail(label=blank_to_none(r["Label"]), value=blank_to_none(r["Value"]))
                for r in details
                if blank_to_none(r["Label"]) and blank_to_none(r["Value"])
            ],
            menu_items=[
                MenuItem(
                    category=blank_to_none(r["Category"]),
                    name=blank_to_none(r["Dish"]),
                    portion=blank_to_none(r["Portion"]),
                    price=r["Price"],
                    price_text=blank_to_none(r["As written"]),
                )
                for r in menu
                if blank_to_none(r["Dish"])
            ],
        )
        try:
            st.session_state.saved_as = sheet.append(corrected, st.session_state.image_names)
        except SaveError as e:
            st.error(str(e))
        else:
            st.rerun()

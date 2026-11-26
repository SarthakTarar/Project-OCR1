# Khana Khazana – Menu & Profile Extractor

A small web app for collecting home-cook leads. Upload a photo of a home cook's menu card, poster or profile,
and AI reads it into clean rows in a shared Google Sheet: kitchen name, phone numbers, socials, and every dish with its price.

![Sample menu](samples/nani_ki_handi_menu.jpg)

## What it can do

- **Reads menu and profile images**: JPG, PNG or WebP, including phone photos (rotation is fixed automatically).
  Several images can be uploaded together as pages of the same menu.
- **Pulls out the kitchen's details**: business name, cook/owner, phone/WhatsApp numbers, emails, address,
  Instagram/website, and extras like timings, delivery area, minimum order, payment modes and offers.
- **Pulls out the full menu**: every dish with its category (Thali, Parathas, Sweets…), portion (Half, 250 g, 4 pcs)
  and price. A dish with several sizes, like *Dal Makhani – Half / Full ₹90 / ₹160*, becomes one row per size.
- **Handles Indian menus**: ₹ / Rs prices, Hindi and other Indian scripts (kept in the original script).
- **Lets you check before saving**: the result is shown in editable tables; fix any cell, add or delete rows, then save.
- **Saves to one shared master sheet**: everyone on the team adds to the same Google Sheet, so there is one list, not a file per upload.
  - **Kitchens** tab: one row per kitchen with an ID (K001, K002…) and all its details.
  - **Menu** tab: one row per dish, linked to its kitchen ID.
  - Need Excel? In the sheet: **File → Download → Microsoft Excel**.
- **Team password**: optional shared password so only your team can use the page.
- **Free to run**: uses Gemini's free tier (a few seconds per image). Without a Gemini key it falls back to a local
  Ollama model on your own PC (free and offline, but slow).

## How it works

```
photo(s) ──► Gemini (or local Ollama) ──► structured data ──► review & correct ──► Google Sheet
```

| File | What it does |
| --- | --- |
| `app.py` | Streamlit web page: upload, review/edit tables, save |
| `extractor.py` | Prepares images, asks the AI model for structured output, cleans it into rows |
| `sheets.py` | Appends kitchens and dishes to the master Google Sheet |
| `samples/` | A sample menu image to try it with |

## Setup

### 1. Install

Needs Python 3.10+.

```bash
pip install -r requirements.txt
```

### 2. Google Sheet + service account

1. In a Google Cloud project (no billing account needed), enable the **Google Sheets API** and **Google Drive API**.
2. Create a service account and download a JSON key for it.
3. Create a Google Sheet and share it with the service account's email (`...@....iam.gserviceaccount.com`) as **Editor**.
   The app creates the Kitchens and Menu tabs and headers on the first save.

### 3. Gemini API key (free)

Create a key at https://aistudio.google.com/apikey. Leave it empty to use Ollama instead
(`ollama pull qwen3-vl:2b-instruct`, and keep the Ollama app running).

### 4. Secrets

Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill in:

- `GEMINI_API_KEY`: your Gemini key
- `APP_PASSWORD`: team password (empty = no password)
- `SHEET_ID`: the long id in the sheet URL, `docs.google.com/spreadsheets/d/<SHEET_ID>/edit`
- `[gcp_service_account]`: every field from the service account's JSON key

**Never commit `secrets.toml` or the JSON key.** Both are in `.gitignore`.

### 5. Run

```bash
streamlit run app.py
```

Open http://localhost:8501. On Windows with several Pythons installed, use `py -3.14 -m streamlit run app.py`
(or whichever version has the requirements installed).

## Deploy for the team (free, always on)

1. Push this repo to GitHub (keep it private).
2. On https://share.streamlit.io, create an app from the repo with `app.py` as the entry file.
3. In **App settings → Secrets**, paste the full contents of your local `.streamlit/secrets.toml`.
4. Set `APP_PASSWORD` there, then share the app URL and password with the team.

Ollama can't run on Streamlit Cloud, so the deployed app needs `GEMINI_API_KEY`.

## Limits

- Gemini's free tier has a daily request limit; when one model is busy or out of quota the app tries the next one.
- Always glance over the result before saving: blurry photos or handwritten menus can be misread.

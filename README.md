# Ramadan 2027 launches dashboard

A public page that shows whether the 300 new Ramadan 2027 designs are on track: created and launched against the weekly plan, with a forecast.

- **Data**: Collection Studio (CT) API, designs in the "Ramdan 2027" collection. Counts only; no design codes, titles or images are published.
- **Targets**: read from the targets Google Sheet on every refresh (Designers and Settings tabs). If the sheet can't be read, the last saved targets (`plan.json`) are used and the page says so.
- **Refresh**: `.github/workflows/refresh.yml` runs every 15 minutes, rebuilds `site/data.json` with `build_data.py`, and deploys `site/` to GitHub Pages.

## Secrets (Settings → Secrets and variables → Actions)
- `CT_API_KEY`: a CT API key with only `skus:read`.
- `GOOGLE_SERVICE_ACCOUNT_JSON` (optional): a Google service account key that can view the targets sheet. Without it, the sheet must be shared as "Anyone with the link: Viewer".

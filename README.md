# PDF Generator

Design a template once (page size, static text/images, variable fields), then
call one API with data to get a temporary download link for a **PDF, PNG or JPG**.
Generated files live in Redis and expire after `DOCUMENT_TTL_SECONDS` (default 5 min).

> Authentication is not implemented yet: every endpoint is public. Add it
> before exposing the service outside a trusted network.

## Run locally

```bash
sudo apt install redis-server libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
                 fonts-noto-core fonts-dejavu fonts-liberation   # system deps
python3 -m venv venv && venv/bin/pip install -r requirements.txt
cp .env.example .env
venv/bin/python manage.py migrate
venv/bin/python manage.py runserver
venv/bin/python manage.py test tests
```

## Flow

1. `POST /api/v1/assets/` – upload images (multipart field `file`; PNG/JPEG/WEBP, ≤ 5 MB).
2. `POST /api/v1/templates/` – create a template with a layout (draft).
3. `POST /api/v1/templates/{id}/preview/` – render the draft with sample data (returns the file).
4. `POST /api/v1/templates/{id}/publish/` – freeze the draft as version N.
5. `GET|POST /api/v1/generate/{slug}/` – fill the published version → `download_url`.
6. `GET /api/v1/documents/{token}/download/` – download (410 once expired).

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/page-sizes/` | A3, A4, A5, A6, LETTER, LEGAL, CUSTOM |
| GET | `/api/v1/fonts/` | Allowed font families |
| GET/POST | `/api/v1/assets/` | List / upload |
| GET/DELETE | `/api/v1/assets/{id}/` | Delete returns 409 if a template uses it |
| GET/POST | `/api/v1/templates/` | List (`?status=`, `?search=`) / create |
| GET/PUT/PATCH/DELETE | `/api/v1/templates/{id}/` | Edit the draft |
| GET/POST | `/api/v1/templates/{id}/preview/` | Body: `{"data": {...}, "format": "png", "dpi": 100, "layout": {...optional unsaved layout}}`. Missing fields get sample values. |
| POST | `/api/v1/templates/{id}/publish/` | Creates a new immutable version |
| POST | `/api/v1/templates/{id}/archive/` | Generate stops working |
| POST | `/api/v1/templates/{id}/duplicate/` | Optional `{"name": "..."}` |
| GET | `/api/v1/templates/{id}/versions/` | |
| GET | `/api/v1/templates/{id}/schema/` | Fields + example GET/POST requests (`?draft=1` for the draft) |
| GET/POST | `/api/v1/generate/{slug}/` | See below |
| GET | `/api/v1/documents/{token}/download/` | `?inline=1` to open in browser |

## Generate

Data can come from query parameters, the JSON body, or both (body wins):

```bash
# query parameters
curl "http://localhost:8000/api/v1/generate/invoice/?customer_name=Rahul%20Sharma&amount=12500.50&format=pdf"

# JSON body
curl -X POST http://localhost:8000/api/v1/generate/invoice/ \
  -H 'Content-Type: application/json' \
  -d '{"format": "png", "dpi": 150, "file_name": "inv-42",
       "data": {"customer_name": "Rahul", "amount": 12500.5,
                "items": [{"name": "Plan A", "qty": 1}],
                "signature": "data:image/png;base64,iVBOR..."}}'
```

Control parameters (reserved, cannot be field keys): `format` (`pdf`|`png`|`jpg`,
default = template's `default_format`), `dpi` (72–300, images only, default 150),
`file_name`.

Tables in query parameters must be JSON-encoded: `?items=[{"name":"A","qty":1}]`.
Variable images must be base64 data URIs (≤ 2 MB); URLs are not fetched.

Response `201`:

```json
{
  "document_id": "a0b4…",
  "download_url": "http://localhost:8000/api/v1/documents/ruzLAb…/download/",
  "format": "pdf",
  "file_name": "inv-42.pdf",
  "size_bytes": 9258,
  "expires_at": "2026-11-27T09:26:45Z",
  "expires_in": 300,
  "template": "invoice",
  "template_version": 1,
  "warnings": ["Ignored unknown field(s): foo"]
}
```

Errors: `400 {"errors": {"amount": ["Must be a number."], "items.0.qty": [...]}}`,
`404` unknown slug, `409` template not published, `500` render failure.

## Layout JSON

Units are millimetres from the top-left of the page. Full rules: `rendering/layout.py`.

```json
{
  "page": {"size": "A4", "orientation": "portrait",
           "background_color": "#ffffff", "background_asset_id": null},
  "elements": [
    {"id": "title", "type": "text", "mode": "static", "content": "INVOICE",
     "x": 20, "y": 15, "w": 100, "h": 12, "z": 1,
     "style": {"font_family": "Noto Sans", "font_size": 20, "bold": true, "color": "#1e5ac8"}},

    {"id": "name", "type": "text", "mode": "variable", "key": "customer_name",
     "data_type": "string", "required": true, "max_length": 120,
     "x": 20, "y": 35, "w": 90, "h": 8,
     "style": {"overflow": "shrink", "font_size": 12, "min_font_size": 7}},

    {"id": "amount", "type": "text", "mode": "variable", "key": "amount",
     "data_type": "currency", "format": {"currency": "INR", "decimals": 2},
     "x": 150, "y": 35, "w": 40, "h": 8, "style": {"align": "right"}},

    {"id": "logo", "type": "image", "mode": "static", "asset_id": "<uuid>", "fit": "contain",
     "x": 160, "y": 10, "w": 35, "h": 20},

    {"id": "sign", "type": "image", "mode": "variable", "key": "signature",
     "x": 150, "y": 250, "w": 40, "h": 20},

    {"id": "items", "type": "table", "key": "items", "max_rows": 15,
     "columns": [{"key": "name", "label": "Item", "width_mm": 100},
                 {"key": "qty", "label": "Qty", "data_type": "number"}],
     "x": 20, "y": 60, "w": 170, "h": 120, "style": {"stripe_color": "#f5f5f5"}},

    {"id": "line", "type": "shape", "shape": "line", "x": 20, "y": 55, "w": 170, "h": 0,
     "style": {"border_color": "#888888", "border_width_mm": 0.3}},

    {"id": "qr", "type": "qrcode", "mode": "variable", "key": "verify_url",
     "x": 20, "y": 250, "w": 25, "h": 25}
  ]
}
```

- `data_type`: `string` | `number` | `currency` | `date` (accepts `YYYY-MM-DD`, `DD-MM-YYYY`, `DD/MM/YYYY`; format with `{"pattern": "%d %b %Y"}`).
- Text `style.overflow`: `wrap` (default), `clip`, `shrink` (auto-reduce font down to `min_font_size`).
- Mixed English/Hindi text works out of the box (Noto Sans Devanagari fallback).

## Layout of the code

```
rendering/        pure rendering pipeline (no views)
  layout.py       layout schema validation (security boundary for CSS)
  payload.py      incoming data validation/coercion, sample data
  html_builder.py layout + data → HTML
  text_fit.py     shrink-to-fit measurement
  fetcher.py      WeasyPrint URL fetcher: only data: and asset:// allowed
  pdf.py          HTML → PDF → PNG/JPG
doc_templates/    Template, TemplateVersion, TemplateAsset + designer API
documents/        generate + download API, Redis storage, audit log
tests/
```

## Deploy on Render (backend) + Neon (Postgres) + Render Key Value (Redis)

- **Build command:** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput`
- **Start command:** `gunicorn pdf_generator.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
- **Environment:** set every key from `.env.example` in the Render dashboard (the `.env` file is not deployed).
  `DJANGO_ALLOWED_HOSTS` = the Render domain, `TRUST_X_FORWARDED_PROTO=True`,
  `CORS_ALLOWED_ORIGINS` = the Vercel URL, `DATABASE_CONN_MAX_AGE=0` for a Neon `-pooler` host.
- **Uploads:** template images are stored in Postgres (Neon), so they survive redeploys;
  no Render Disk or `MEDIA_ROOT` is needed. Remove any `MEDIA_ROOT` env var on Render.
- **Fonts:** Hindi/Devanagari text needs the Noto Devanagari font on the server; if it renders as
  boxes, deploy with Docker and install `fonts-noto-core`.
- **Frontend (Vercel):** set `VITE_API_BASE=https://<render-domain>/api/v1`.

## Production notes

- Use a dedicated Redis DB for `DOCUMENTS_REDIS_URL` with `maxmemory-policy volatile-ttl`
  (or `noeviction`) so files aren't evicted before they expire. Size it as
  requests/min × TTL minutes × average file size.
- Template images are served from the database at `/api/v1/assets/<id>/file/` (cached by browsers).
- Behind a proxy, `client_ip` and throttling use `REMOTE_ADDR`; configure
  `NUM_PROXIES` in `REST_FRAMEWORK` so the real client IP is used.
- Install the fonts listed in `PDF_FONTS` in the Docker image and run `fc-cache -f`.

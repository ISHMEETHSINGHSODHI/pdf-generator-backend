"""Read generate/preview input from query parameters and/or a JSON body.

Accepted shapes (all can be combined; body wins over query string):

    GET  /api/v1/generate/invoice/?customer_name=Rahul&amount=100&format=png
    POST /api/v1/generate/invoice/   {"data": {"customer_name": "Rahul"}, "format": "pdf"}
    POST /api/v1/generate/invoice/   {"customer_name": "Rahul", "format": "pdf"}   # flat body
"""

from rendering.layout import RESERVED_KEYS

CONTROL_KEYS = ("format", "dpi", "file_name")


def collect(request) -> tuple[dict, dict]:
    """Return (data, options)."""
    query = request.query_params
    body = request.data if isinstance(request.data, dict) else {}
    # QueryDict bodies (form posts) -> plain dict of last values
    if hasattr(body, "dict"):
        body = body.dict()

    query_data = {k: query.get(k) for k in query.keys() if k not in RESERVED_KEYS}
    if isinstance(body.get("data"), dict):
        body_data = body["data"]
    else:
        body_data = {k: v for k, v in body.items() if k not in RESERVED_KEYS}

    options = {}
    for key in CONTROL_KEYS:
        if body.get(key) not in (None, ""):
            options[key] = body[key]
        elif query.get(key) not in (None, ""):
            options[key] = query.get(key)

    return {**query_data, **body_data}, options

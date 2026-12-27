"""Simple or Detailed: how much a step's page shows. Simple is shown until a person
chooses; the choice is remembered by the browser and shared with the dashboard."""
from __future__ import annotations

from urllib.parse import urlencode

from fastapi import Request

COOKIE = "le_view"
VIEWS = ("simple", "detailed")
_YEAR_S = 365 * 24 * 3600


def view_of(request: Request) -> str:
    for chosen in (request.query_params.get("view"), request.cookies.get(COOKIE)):
        if chosen in VIEWS:
            return chosen
    return VIEWS[0]


def keep_view(request: Request, response):
    """Remember a view chosen with this page's switch. The dashboard's own script reads the
    cookie too, so it is open to scripts; it holds nothing else."""
    if request.query_params.get("view") in VIEWS:
        response.set_cookie(COOKIE, request.query_params["view"], max_age=_YEAR_S, path="/", samesite="lax")
    return response


def view_context(request: Request) -> dict:
    def link(view: str) -> str:
        kept = [(k, v) for k, v in request.query_params.multi_items() if k not in ("view", "notice", "full")]
        return f"{request.url.path}?{urlencode([*kept, ('view', view)])}"
    return {"view": view_of(request), "view_link": link}

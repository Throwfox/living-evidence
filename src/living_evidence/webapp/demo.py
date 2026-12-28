"""The public copy of the app: `living-evidence-ui --demo`.

It can only be read. The server refuses every request except the reading of the pages
named in `_OPEN`, so a page or an action added to the app later is closed here until
someone opens it on purpose. What is left on an open page follows from the same list:
forms are switched off and links to closed pages stop being links. The pages themselves
leave out costs, paths, notes and long passages (`read_only` in the templates).
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from living_evidence.tools.dashboard.wording import excerpt

NOTICE = "This is a read-only demo. Running steps needs your own copy of Living Evidence."
README_URL = "https://github.com/Throwfox/living-evidence#readme"
MOST_WORDS = 20                      # of a passage from a paper, whatever the settings say

_NAME = r"[^/]+"
_OPEN = re.compile("|".join((
    r"/", r"/healthz", r"/favicon\.ico", r"/static/logo/[\w.-]+", r"/dashboard-assets/(?:fonts/)?[\w.-]+",
    rf"/store/{_NAME}(?:/protocol|/step/{_NAME}|/terms/answers)?",
    rf"/store/{_NAME}/dashboard(?:/about|/data|/data/\w+\.csv|/q/{_NAME})?")))
# Parts of an address that start work, open a form or put words of the visitor's on the page.
_IGNORED = {"notice", "estimate", "query", "edit", "deleted"}


@dataclass(frozen=True)
class ReadOnly:
    """What the public copy runs with."""
    passage_words: int = MOST_WORDS
    noindex: bool = True
    notice: str = NOTICE
    readme: str = README_URL


def read_settings(config_path: str | Path) -> ReadOnly:
    """From config.json: `demo.noindex` (kept on unless it is false) and
    `public_site.passage_words` (never more than MOST_WORDS here)."""
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    config = config if isinstance(config, dict) else {}

    def block(name: str) -> dict[str, Any]:
        found = config.get(name)
        return found if isinstance(found, dict) else {}
    words = block("public_site").get("passage_words", MOST_WORDS)
    if not isinstance(words, int) or isinstance(words, bool) or words < 0:
        words = MOST_WORDS
    return ReadOnly(passage_words=min(words, MOST_WORDS), noindex=block("demo").get("noindex", True) is not False)


def is_open(method: str, path: str) -> bool:
    return method in ("GET", "HEAD") and bool(_OPEN.fullmatch(path))


# ---- what is drawn ----

def passage(text: str | None, limit: int, near: str | None = None) -> str:
    """At most `limit` words of a paper's text, around the first number of `near`."""
    number = re.search(r"-?\d+(?:\.\d+)?", near or "")
    return excerpt(text or "", limit, float(number.group(0)) if number else None)


_TAG = re.compile(r"<(script|style)\b.*?</\1>|<form\b[^>]*>|</form>|<a\b[^>]*>", re.S | re.I)
_HREF = re.compile(r'\shref="([^"]*)"')


def switch_off(page: str) -> str:
    """The page with its forms disabled and without links to what is closed. The templates
    escape ">" in what they fill in, so a tag ends at the first one."""
    off = html.escape(NOTICE)
    inside = False                    # a form that would change something

    def change(found: re.Match) -> str:
        nonlocal inside
        tag = found.group(0)
        if tag.startswith("<form"):
            inside = bool(re.search(r'method="post"', tag, re.I))
            if not inside:
                return tag
            return re.sub(r'\s(?:action|onsubmit)="[^"]*"', "", tag) + f'<fieldset class="off" disabled title="{off}">'
        if tag == "</form>":
            was, inside = inside, False
            return "</fieldset></form>" if was else tag
        if tag.startswith("<a"):
            href = _HREF.search(tag)
            target = html.unescape(href.group(1)) if href else ""
            starts = _IGNORED & {k for k, _ in parse_qsl(urlsplit(target).query, keep_blank_values=True)}
            if not target.startswith("/") or target.startswith("//") or (not starts and is_open("GET", unquote(urlsplit(target).path))):
                return tag
            acts = re.search(r'class="[^"]*\bbtn\b', tag) or target.endswith("/saved")
            return _HREF.sub(' data-off aria-disabled="true"' + (f' title="{off}"' if acts else ""), tag, count=1)
        return tag
    return _TAG.sub(change, page)


# ---- the server's side ----

def install(app: FastAPI, settings: ReadOnly) -> None:
    @app.middleware("http")
    async def read_only(request: Request, call_next):
        if not is_open(request.method, request.scope["path"]):
            response = _refused(app, request)
        else:
            asked = parse_qsl(request.scope["query_string"].decode("latin-1"), keep_blank_values=True)
            request.scope["query_string"] = urlencode([(k, v) for k, v in asked if k not in _IGNORED]).encode("latin-1")
            response = await call_next(request)
            if response.headers.get("content-type", "").startswith("text/html"):
                body = switch_off(b"".join([part async for part in response.body_iterator]).decode("utf-8")).encode("utf-8")
                kept = [(k, v) for k, v in response.raw_headers if k.lower() != b"content-length"]
                response = Response(content=body, status_code=response.status_code)
                response.raw_headers = [*kept, (b"content-length", str(len(body)).encode())]
        if settings.noindex:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response


def _refused(app: FastAPI, request: Request) -> Response:
    if "text/html" in request.headers.get("accept", ""):
        return app.state.templates.TemplateResponse(request, "demo_refused.html", {"slug": None}, status_code=403)
    return JSONResponse({"detail": NOTICE}, status_code=403)

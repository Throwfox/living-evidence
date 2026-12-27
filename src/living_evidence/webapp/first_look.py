"""Show a page at once, even when what it says takes a moment to work out.

The first visit after the app starts, or after a step changed thousands of files, has
to read the project. A browser then gets the page's frame, saying that it is checking,
and the frame asks for the finished page. Nothing is guessed meanwhile: no earlier
status is shown. Other clients simply wait for the finished page.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Callable

from fastapi import Request

from living_evidence.webapp.answers import one_look

PATIENCE_S = 0.6
_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="le-page")


def page_or_checking(request: Request, build: Callable[[], Any], frame: Callable[[], dict[str, Any]]):
    """`build()` when it is ready in time; otherwise a page with the title, text and rows
    of `frame()`. The work goes on, and what it finds is kept for the finished page."""
    def page():
        with one_look():
            return build()
    if "text/html" not in request.headers.get("accept", "") or request.query_params.get("full"):
        return page()
    work = _workers.submit(page)
    if wait([work], timeout=PATIENCE_S).done:
        return work.result()
    return request.app.state.templates.TemplateResponse(
        request, "checking.html", {"rows": [], "slug": None, **frame()},
        headers={"Cache-Control": "no-store", "Vary": "Accept"})

"""ASGI entry point of the control panel: the Streamlit app plus ``GET /api/version``.

``tools/app/run_app.py`` serves this module instead of ``app.py`` so a running panel can say which
commit it loaded. ``tools/app/restart_panel.py`` reads that to prove a restart took.
"""

from __future__ import annotations

import os

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from streamlit.starlette import App

from src.build_info import build_identity

# Captured once, as this process loads the app, never per request: a panel left running
# keeps reporting the commit it started on, whatever HEAD has moved to since.
IDENTITY = {**build_identity(), "pid": os.getpid()}


async def _version(request: Request) -> JSONResponse:
    return JSONResponse(IDENTITY, headers={"Cache-Control": "no-store"})


app = App("app.py", routes=[Route("/api/version", _version)])

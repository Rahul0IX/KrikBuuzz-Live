"""Serve the built React client from the API process, so one service is the whole product.

Real files under the client's dist folder are served as they are (hashed assets are cached for a
year). Any other GET that is not an API or WebSocket path gets index.html, so deep links work.
Unknown /api paths still return the JSON 404 and never fall through to the page.
"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

NO_FALLBACK = ("api", "ws")


def find_client_dir(configured: str | None) -> Path | None:
    candidates = [Path(configured)] if configured else [
        Path(__file__).resolve().parents[2] / "client" / "dist",
        Path("/app/client/dist"),
    ]
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


def mount_client(app: FastAPI, root: Path) -> None:
    root = root.resolve()
    index = root / "index.html"

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def client(path: str):
        first = path.split("/", 1)[0]
        if first in NO_FALLBACK:
            raise HTTPException(404, "Not found")
        target = (root / path).resolve()
        if path and target.is_file() and root in target.parents:
            # Hashed assets never change; anything else (index.html, the service worker) must be re-checked.
            headers = {"Cache-Control": "public, max-age=31536000, immutable" if first == "assets" else "no-cache"}
            return FileResponse(target, headers=headers)
        if first == "assets":
            raise HTTPException(404, "Not found")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

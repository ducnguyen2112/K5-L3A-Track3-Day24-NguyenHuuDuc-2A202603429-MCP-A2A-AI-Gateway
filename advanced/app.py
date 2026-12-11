"""Local MCP Apps host and AG-UI frontend: python -m advanced.app."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from mcp import Client
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .agui import EVENT, RunEngine
from .case_review import RESOURCE_URI, ROOT, build_server

WEB = Path(__file__).parent / "web"


def build_app(root: Path = ROOT, engine: RunEngine | None = None) -> Starlette:
    review = build_server(root)
    engine = engine or RunEngine(root)

    def page(name: str) -> HTMLResponse:
        return HTMLResponse(
            (WEB / name).read_text(encoding="utf-8"),
            headers={
                "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; "
                "frame-src 'self'; img-src 'self' data:",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    async def home(request: Request) -> HTMLResponse:
        return page("live.html")

    async def host(request: Request) -> HTMLResponse:
        return page("host.html")

    async def frame(request: Request) -> HTMLResponse:
        async with Client(review) as client:
            resource = await client.read_resource(RESOURCE_URI)
        html = resource.contents[0].text
        return HTMLResponse(
            html,
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; frame-ancestors 'self'",
                "Cache-Control": "no-store",
            },
        )

    async def cases(request: Request) -> JSONResponse:
        async with Client(review) as client:
            response = await client.call_tool("list_cases", {})
        return JSONResponse(response.structured_content)

    async def rpc(request: Request) -> JSONResponse:
        try:
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"error": "Origin rejected"}, status_code=403)
            data = await request.json()
            if data.get("name") not in {"review_case", "flag_case", "list_flagged"}:
                return JSONResponse(
                    {"error": "Tool is not available to this host"}, status_code=400
                )
            async with Client(review) as client:
                response = await client.call_tool(data["name"], data.get("arguments", {}))
            return JSONResponse(response.model_dump(mode="json", by_alias=True, exclude_none=True))
        except (ValueError, TypeError, KeyError):
            return JSONResponse({"error": "Invalid tool request"}, status_code=400)

    async def run(request: Request) -> Any:
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "Origin rejected"}, status_code=403)
        try:
            payload = RunAgentInput.model_validate(await request.json())
            if not isinstance(payload.forwarded_props, dict):
                raise ValueError("forwardedProps must be an object")
        except (ValidationError, ValueError):
            return JSONResponse({"error": "Invalid RunAgentInput"}, status_code=400)
        encoder = EventEncoder(accept="text/event-stream")

        async def stream() -> Any:
            async for event in engine.events(payload):
                yield encoder.encode(EVENT.validate_python(event))

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return Starlette(
        routes=[
            Route("/", home),
            Route("/review", host),
            Route("/review/frame", frame),
            Route("/api/cases", cases),
            Route("/api/review", rpc, methods=["POST"]),
            Route("/run", run, methods=["POST"]),
        ]
    )


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser(description="Day24 local bonus demos")
    parser.add_argument("--port", type=int, default=8024)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    uvicorn.run(build_app(args.root), host="127.0.0.1", port=args.port, log_level="warning")

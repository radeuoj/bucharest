"""Serve the interactive GLB viewer on localhost.

Usage:
    python view_model.py
    python view_model.py --port 9000
    python view_model.py --no-browser

Browsers refuse to fetch a local GLB from a ``file://`` page, so this starts a
tiny read-only HTTP server for the project folder (loopback only) and opens
``viewer/`` in the default browser.  Stop it with Ctrl+C.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_PORT = 8765


class ViewerRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serve project files without cache so edits show up on reload."""

    # HTTP/1.1 keep-alive: the viewer streams hundreds of small chunk GLBs
    # from this server, and reusing six connections is far faster than opening
    # a new TCP connection per file (HTTP/1.0 default).
    protocol_version = "HTTP/1.1"

    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json",
        ".glb": "model/gltf-binary",
        ".png": "image/png",
    }

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def log_message(self, format: str, *args) -> None:
        # Keep the console focused on the startup instructions.
        pass


def make_server(port: int) -> http.server.ThreadingHTTPServer:
    handler = functools.partial(ViewerRequestHandler, directory=str(ROOT))
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve the interactive 3D map viewer on localhost"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Local TCP port (default: {DEFAULT_PORT}; 0 picks a free port)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Start the server without opening a browser window",
    )
    args = parser.parse_args()

    glb_path = ROOT / "output" / "bucharest_tudor_vianu.glb"
    if not glb_path.exists():
        raise SystemExit(
            f"GLB not found: {glb_path}\n"
            "Build it first with:  python build_map.py"
        )

    requested_port = args.port
    try:
        server = make_server(requested_port)
    except OSError as exc:
        if requested_port == 0:
            raise SystemExit(f"Could not start the local server: {exc}") from exc
        print(
            f"Port {requested_port} is unavailable ({exc}); "
            "picking a free port instead."
        )
        server = make_server(0)

    manifest_path = glb_path.parent / "chunks" / "manifest.json"
    if manifest_path.exists():
        import json

        try:
            chunks = len(json.loads(manifest_path.read_text(encoding="utf-8")).get("chunks", []))
            chunk_info = f"{chunks} chunk GLBs (output/chunks/, streamed by LOD)"
        except Exception:
            chunk_info = "output/chunks/ (manifest unreadable; rebuild recommended)"
    else:
        chunk_info = "missing! rebuild with `python build_map.py`"

    host, port = server.server_address
    url = f"http://{host}:{port}/viewer/"
    print("=" * 66)
    print("Tudor Vianu interactive viewer")
    print(f"  Model:  {glb_path}")
    print(f"  Chunks: {chunk_info}")
    print(f"  URL:    {url}")
    print("  Server: loopback only; press Ctrl+C to stop")
    print("=" * 66)

    if not args.no_browser:
        threading.Timer(0.35, webbrowser.open, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

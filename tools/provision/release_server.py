import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re

from firmware_bundle import read_bundle


def create_server(host, port, directory, release, token):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", release):
        raise ValueError("Invalid firmware release name")
    if len(token) < 24:
        raise ValueError("Set FLORABOT_FIRMWARE_TOKEN to a private token of at least 24 characters")
    _, files = read_bundle(directory)
    prefix = f"/v1/firmware/{release}/"
    health = json.dumps({"status": "ok", "release": release}).encode()
    authorization = ("Bearer " + token).encode()

    class FirmwareHandler(BaseHTTPRequestHandler):
        def respond(self, include_body):
            if self.path == "/health":
                data = health
                content_type = "application/json"
            else:
                file_name = self.path.removeprefix(prefix)
                if not self.path.startswith(prefix) or file_name not in files:
                    self.send_error(404)
                    return
                sent = self.headers.get("Authorization", "").encode()
                if not hmac.compare_digest(sent, authorization):
                    self.send_error(401)
                    return
                data = files[file_name]
                content_type = "application/json" if file_name == "manifest.json" else "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if include_body:
                self.wfile.write(data)

        def do_GET(self):
            self.respond(True)

        def do_HEAD(self):
            self.respond(False)

        def log_message(self, *_):
            # No headers, paths or tokens in the default request log.
            pass

    return ThreadingHTTPServer((host, port), FirmwareHandler)


if __name__ == "__main__":
    directory = Path(os.environ.get("FLORABOT_FIRMWARE_DIR", ".pio/provision/firmware"))
    release = os.environ.get("FLORABOT_FIRMWARE_RELEASE", "esp32-classic-runtime-v1")
    token = os.environ.get("FLORABOT_FIRMWARE_TOKEN", "")
    host = os.environ.get("FLORABOT_FIRMWARE_BIND", "127.0.0.1")
    port = int(os.environ.get("FLORABOT_FIRMWARE_PORT", "8780"))
    with create_server(host, port, directory, release, token) as server:
        print(f"Firmware release {release} ready on {host}:{port}", flush=True)
        server.serve_forever()

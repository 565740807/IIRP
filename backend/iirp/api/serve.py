"""Serve the owner's page on its two listeners.

``LOCAL_PORT`` is for this machine: the container publishes it on 127.0.0.1 only. The VPN's
HTTPS proxy (``tailscale serve``) points at ``PROXY_PORT`` instead (published as
IIRP_PROXY_PORT), so the page knows a request came through the proxy by the listener it arrived
on, whatever its Host header says (``iirp.api.app.OwnerLogins``). Only this launcher marks a
proxy listener (``app.state.proxy_port``).
"""

import socket

import uvicorn

from iirp.api.app import app

LOCAL_PORT, PROXY_PORT = 18081, 18082


def listener(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    return sock


def main() -> None:
    app.state.proxy_port = PROXY_PORT
    server = uvicorn.Server(uvicorn.Config(app))
    server.run(sockets=[listener(LOCAL_PORT), listener(PROXY_PORT)])


if __name__ == "__main__":
    main()

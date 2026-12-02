"""Run the installed Service CLI with a listener already bound by the test parent."""

import socket
import sys
from unittest.mock import patch

import uvicorn
from a13n_service.cli import main


def run() -> None:
    listener = socket.socket(fileno=int(sys.argv.pop(1)))
    serve = uvicorn.Server.run

    def serve_bound(server: uvicorn.Server) -> None:
        serve(server, sockets=[listener])

    # Keep the CLI's app construction, logging, TLS, and graceful shutdown.
    # Only the test process's socket selection differs from the installed CLI.
    with listener, patch.object(uvicorn.Server, "run", serve_bound):
        main(prog_name="a13n-service")


if __name__ == "__main__":
    run()

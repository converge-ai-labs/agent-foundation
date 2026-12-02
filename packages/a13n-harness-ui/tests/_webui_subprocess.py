"""Bootstrap for POSIX WebUI children using a listener reserved by the test."""

INHERITED_LISTENER = """
import socket
import sys
from a13n_harness_ui import webui

class InheritedListenerServer(webui.WebUIServer):
    async def serve(self, sockets=None):
        with socket.socket(fileno=int(sys.argv[2])) as listener:
            await super().serve(sockets=[listener])

webui.WebUIServer = InheritedListenerServer
"""

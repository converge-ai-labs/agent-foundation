"""Low-level Python client package for the Agent Environment Interaction Protocol."""

from importlib.metadata import PackageNotFoundError, version

from .browser import (
    CDP_SUBPROTOCOL,
    CDP_TUNNEL_TOKEN_HEADER,
    CdpMessageDecoder,
    CdpTunnelError,
    CdpTunnelTransport,
    encode_cdp_message,
)
from .errors import (
    EIPClientError,
    EIPConnectionError,
    EIPHttpAdmissionError,
    EIPMethodError,
    EIPPreAdmissionError,
    EIPProtocolError,
    EIPRequestTimeoutError,
    EIPRequestTooLargeError,
    EIPSessionStateError,
    EIPTransferError,
    EIPTransportClosedError,
    EIPTransportError,
)
from .file_transfer import EIPComputerObservationReader, EIPFileReader, EIPFileWriter
from .http import HttpTransport, normalize_http_endpoint
from .output import EIPOutputPage, EIPOutputReader
from .requester import RequestCoordinator, SessionRequester
from .screen_stream import EIPScreenStream, ScreenFrame
from .session import EIPDeviceConnection, EIPSession, SessionSelector
from .stdio import StdioTransport
from .transport import ControlFrame, EIPTransport, EIPTransportFrame
from .websocket import AcceptedWebSocketTransport, WebSocketConnection

try:
    __version__ = version("a13n-envd-client")
except PackageNotFoundError:  # pragma: no cover - source-tree imports without installation
    __version__ = "0.0.0"

__all__ = [
    "CDP_SUBPROTOCOL",
    "CDP_TUNNEL_TOKEN_HEADER",
    "AcceptedWebSocketTransport",
    "CdpMessageDecoder",
    "CdpTunnelError",
    "CdpTunnelTransport",
    "ControlFrame",
    "EIPClientError",
    "EIPComputerObservationReader",
    "EIPConnectionError",
    "EIPDeviceConnection",
    "EIPFileReader",
    "EIPFileWriter",
    "EIPHttpAdmissionError",
    "EIPMethodError",
    "EIPOutputPage",
    "EIPOutputReader",
    "EIPPreAdmissionError",
    "EIPProtocolError",
    "EIPRequestTimeoutError",
    "EIPRequestTooLargeError",
    "EIPScreenStream",
    "EIPSession",
    "EIPSessionStateError",
    "EIPTransferError",
    "EIPTransport",
    "EIPTransportClosedError",
    "EIPTransportError",
    "EIPTransportFrame",
    "HttpTransport",
    "RequestCoordinator",
    "ScreenFrame",
    "SessionRequester",
    "SessionSelector",
    "StdioTransport",
    "WebSocketConnection",
    "__version__",
    "encode_cdp_message",
    "normalize_http_endpoint",
]

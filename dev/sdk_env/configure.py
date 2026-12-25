"""Prepare the Service container's private tmpfs and return only its public certificate."""

import base64
import ipaddress
import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from packaging.version import Version

STATE = Path("/tmp/sdk-env")


def configure(url: str, *, from_source: bool) -> None:
    installed = Version(version("a13n-service"))
    if (installed < Version("0.8.0")) and not (from_source and installed == Version("0.0.0")):
        sys.exit(8)
    from a13n_service.settings import Providers

    # The standalone environment runs both the pinned release and a source build.
    # Older images reject unknown TOML keys and do not need this opt-in.
    network = 'private_network_access = "allow_local"\n' if "private_network_access" in Providers.model_fields else ""
    os.umask(0o077)
    STATE.mkdir()
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
    (STATE / "cert.pem").write_bytes(cert)
    (STATE / "key.pem").write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    encryption_key = base64.b64encode(secrets.token_bytes(32)).decode()
    (STATE / "service.toml").write_text(
        f"""[server]
host = "0.0.0.0"
public_url = {json.dumps(url)}
tls_certificate = "{STATE}/cert.pem"
tls_key = "{STATE}/key.pem"
[database]
url = "postgresql+psycopg://sdk@postgres/sdk"
auto_migrate = false
[redis]
url = "redis://redis:6379/0"
[objects]
root = "/app/var/objects"
[encryption]
active_key_id = "sdk"
[encryption.keys]
sdk = "{encryption_key}"
[providers]
http_origins = ["http://model:8080"]
{network}[telemetry]
log_format = "json"
log_stdout = false
log_file = "{STATE}/service.log"
log_file_max_mb = 1
log_file_backups = 1
trace_content = "none"
"""
    )
    sys.stdout.buffer.write(cert)


if __name__ == "__main__":
    configure(sys.argv[1], from_source=sys.argv[2] == "source")

# a13n Envd Client

`a13n-envd-client` is the low-level Python client for Envd's Environment Interaction Protocol (EIP). The import package is `a13n_envd_client`. Python 3.13 or later is required.

Use this package when implementing an Environment Provider or a trusted EIP integration. Most applications should start with [`a13n-harness`](../a13n-harness/README.md), which owns fixed-target execution adaptation. Service or the embedding Host manages target resources through vendor-specific Environment Providers; Envd supplies the shared execution path.

## Public surface

- Generated EIP 1.0 models, codecs, method metadata, and typed `EIPClient` operations for every protocol method in `a13n_envd_client.eip.v1`.
- `EIPDeviceConnection`: Device initialization, descriptor and directory discovery, independent Session acquisition, and physical transport ownership.
- `EIPSession`: fixed-cwd execution scope, readiness, keepalive, monotonic descriptor refresh, clean close, abort, and transfer helpers.
- `StdioTransport`, `HttpTransport`, and `AcceptedWebSocketTransport` over trusted Host-provided pipes, an authenticated HTTP(S) endpoint, or an already-authenticated reverse-WebSocket connection.
- `EIPFileReader` and `EIPFileWriter`: bounded binary transfer, integrity evidence, explicit commit, and staged-writer abort.
- `EIPComputerObservationReader`, through `EIPSession.observe_computer()`: verified screenshot transfer for an opted-in desktop.
- `EIPOutputReader` and `EIPOutputPage`: contiguous retained-output paging and producer/completeness evidence.
- `RequestCoordinator`: bounded concurrent request correlation, data-frame routing, cancellation, and typed errors.
- `EIPTransport`, frame types, and `WebSocketConnection` for custom carrier adapters.

The package does not install or launch Envd, allocate its required private runtime directory, issue credentials, or start a WebSocket listener. Those responsibilities belong to the Provider or Host.

## Connect to an existing daemon

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport,
        expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        print(device.descriptor.system_info)
        if "device.metrics" in device.descriptor.available_methods:
            report = await device.metrics()
            print(report.sample)  # None until the first configured sample completes.
        async with await device.open_session() as session:
            descriptor = await session.describe()
            print(descriptor.device_id, descriptor.generation, descriptor.session_id)


if __name__ == "__main__":
    asyncio.run(main())
```

This example requires an existing configured daemon and its credential. The endpoint is its base URL. Initialization creates no Session. `open_session()` establishes readiness; closing a Session preserves its siblings. The Device owner separately closes the carrier, without destroying the external workspace or daemon.

HTTPS attachments use the operator's environment proxy settings; permitted plaintext loopback/private links stay direct. `verify=True` is the independent default. A caller can supply an SSL context or CA path, or explicitly disable certificate/hostname checks with `False`. The low-level package does not read Harness's `A13N_OUTBOUND_TLS_VERIFY` setting.

The [Python EIP client guide](../../docs/a13n-envd/python-client.md) covers every transport/session option, all error classes, explicit writer commit, output paging, timeout semantics, and the complete generated method reference. The [Envd operator guide](../../docs/a13n-envd/configuration.md) owns standalone bootstrap, including `A13N_ENVD_RUNTIME_DIR`.

## Device browser control

A Device with advertised `browser.*` methods supports `browser_describe()`, `browser_prepare(slot)`, `browser_open_cdp(slot, tunnel_token=...)`, and `browser_stop(slot, action=...)` without opening a Session. Use the slot returned by the most recent state observation and wait for `prepared` before requesting a tunnel. See the [Device browser contract](../../spec/a13n-envd/12-browser.md) for policy and status semantics.

Use `CdpTunnelTransport` to adapt an authenticated, accepted `a13n.cdp.v1` WebSocket into a message-oriented CDP connection. Wire its receive, binary-send, and close callbacks to the accepted socket. The adapter cancels a graceful close after two seconds. Supply `abort_socket` when cancelling the close callback can leave the connection open. `encode_cdp_message` and `CdpMessageDecoder` expose the same framing separately for other integrations.

## Failure semantics

A carrier timeout, cancellation, or connection failure does not prove an already dispatched mutation failed or was absent. The client does not automatically retry ambiguous operations. Reconcile with the same operation ID and semantic request where permitted, a receipt, or native-state inspection.

Operations with `context.timeout_ms` get their operation budget plus response allowance; without a configured coordinator timeout the allowance is 30 seconds. HTTP control reads follow the same operation-plus-allowance model while retaining their separate connect/write/pool timeouts. Initialization and readiness have their own enclosing deadlines.

## Validate

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

## Versioning and generation

The client and native daemon share one Envd stable `X.Y.Z` or RC `X.Y.Z-rc.N` release identity. Python metadata uses PEP 440 `X.Y.ZrcN`; native artifacts retain SemVer spelling. EIP's source version is independent of the package release. Peers do not negotiate or compare protocol versions; interoperability depends on the actual schemas and advertised methods.

The IDL and repository generator own the wire artifacts. Do not hand-edit generated Python models or methods. See [protocol source and generation](../../spec/a13n-envd/08-protocol-source-client-and-generation.md).

## License

[Apache License 2.0](LICENSE).

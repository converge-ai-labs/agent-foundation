"""Exercise filesystem Sandbox through EIP on Linux with Landlock ABI >= 3.

Run: python3 landlock_linux.py /path/to/a13n-envd
No bubblewrap, root, user namespaces, or external network is required.
"""

import argparse
import os
import shlex
import tempfile
import time
from pathlib import Path

from egress_linux import Device


def request(device, sandbox=None, policy=None):
    return {
        "expected_device_id": device.descriptor["device_id"],
        "expected_generation": device.descriptor["generation"],
        "configuration": {
            "working_directory": str(device.workspace),
            **({"sandbox": sandbox} if sandbox is not None else {}),
            **({"egress": policy} if policy is not None else {}),
        },
    }


def read(device, path, operation, error=None):
    return device.call(
        "file.read_text",
        {
            "context": {"operation_id": operation},
            "path": {"path": str(path)},
            "line_limit": 10,
            "max_line_length": 1024,
        },
        error=error,
    )


def verify_filesystem(binary, user=None, mode="inherit"):
    policy = {"destinations": {"mode": "allowlist", "hosts": []}} if mode == "controlled" else None
    with (
        tempfile.TemporaryDirectory(
            prefix="a13n-landlock-test-", dir=None if mode == "inherit" else "/var/tmp"
        ) as temporary,
        tempfile.TemporaryDirectory(prefix="a13n-landlock-reference-") as reference,
    ):
        root = Path(temporary)
        readonly = root / "readonly" if mode == "inherit" else Path(reference)
        readonly.mkdir(exist_ok=True)
        (readonly / "input").write_text("read-only input")
        denied = root / "denied"
        denied.mkdir()
        (denied / "input").write_text("hidden input")
        (denied / "directory").mkdir()
        sandbox = {
            "mode": "filesystem",
            "grants": [
                {"path": str(root / "workspace"), "access": "read_write"},
                {"path": str(readonly), "access": "read_only"},
            ],
        }
        device = Device(
            binary,
            root,
            egress=mode,
            execution={"uid": os.geteuid() if user is None else user, "gid": os.getegid() if user is None else user},
            sandbox=sandbox,
            user=user,
        )
        try:
            device.open(policy)
            boundary = device.call("environment.describe", {"context": {"operation_id": "describe"}})["descriptor"][
                "boundary"
            ]
            assert boundary["backend"] == "linux_landlock", boundary
            assert boundary["landlock_abi"] >= 3, boundary
            assert boundary["privilege_gain_blocked"], boundary
            assert boundary["sandbox"]["grants"] == sorted(sandbox["grants"], key=lambda grant: grant["path"])
            assert read(device, readonly / "input", "read-ro")["text"] == "read-only input"
            for index, path in enumerate([denied / "input", root / "envd.json", root / ".a13n" / ".env"]):
                read(
                    device,
                    path,
                    f"read-denied-{index}",
                    error="denied",
                )
            for path, operation, error in [
                (device.workspace / "rpc", "write-rw", None),
                (readonly / "rpc", "write-ro", "denied"),
                (denied / "rpc", "write-denied", "denied"),
            ]:
                device.call(
                    "file.write_text",
                    {
                        "context": {"operation_id": operation},
                        "path": {"path": str(path)},
                        "text": "rpc",
                        "mode": "create",
                    },
                    error=error,
                )
            # Every fixture is writable by the execution account before Landlock.
            # These assertions therefore exercise the boundary, not Unix permissions.
            probe = f"""import ctypes,errno,os,pathlib,subprocess
ro=pathlib.Path({str(readonly)!r}); denied=pathlib.Path({str(denied)!r})
def rejects(action):
 try: action()
 except OSError as error:
  assert error.errno in [errno.EACCES,errno.EPERM,errno.EXDEV],error
  return
 raise AssertionError('operation escaped Landlock')
assert ctypes.CDLL(None).prctl(39,0,0,0,0)==1
assert 'HOST_ONLY_SECRET' not in os.environ
assert 'HTTPS_PROXY' not in os.environ
assert (ro/'input').read_text()=='read-only input'
for directory in [ro,denied]:
 rejects(lambda: (directory/'new').write_text('bad'))
 rejects(lambda: os.truncate(directory/'input',0))
 rejects(lambda: (directory/'input').unlink())
 rejects(lambda: (directory/'input').rename(directory/'moved'))
 rejects(lambda: (directory/'new-directory').mkdir())
rejects(lambda: (denied/'input').read_text())
rejects(lambda: (denied/'directory').rmdir())
os.symlink(denied/'input','escape-link')
rejects(lambda: pathlib.Path('escape-link').read_text())
rejects(lambda: os.link(ro/'input','escape-hardlink'))
pathlib.Path('created').write_text('original')
rejects(lambda: pathlib.Path('created').rename(ro/'moved'))
os.truncate('created',3)
assert pathlib.Path('created').read_text()=='ori'
os.rename('created','renamed'); os.link('renamed','linked')
pathlib.Path('renamed').unlink(); pathlib.Path('linked').unlink()
pathlib.Path('directory').mkdir(); pathlib.Path('directory').rmdir()
# Metadata remains governed by the account, including outside grants.
os.chmod(ro/'input',0o600); os.utime(ro/'input',(1,1))
os.chmod(denied/'input',0o600)
rejects(lambda: (ro/'input').write_text('still denied'))
rejects(lambda: (denied/'input').read_text())
home=pathlib.Path(os.environ['HOME']); tmp=pathlib.Path(os.environ['TMPDIR'])
(home/'home-file').write_text('private'); (tmp/'tmp-file').write_text('private')
assert subprocess.run(['/bin/sh','-c','cat '+str(denied/'input')],capture_output=True).returncode!=0
assert subprocess.run(['/bin/sh','-c','printf child > child-created']).returncode==0
print('landlock-ready')
"""
            assert device.success("python3 -c " + shlex.quote(probe)).strip() == "landlock-ready"
            home = Path(device.success('printf %s "$HOME"'))
            device.close()
            assert not home.exists(), "private HOME survived Session cleanup"
            assert (device.workspace / "child-created").read_text() == "child"
            discovery = {
                "expected_device_id": device.descriptor["device_id"],
                "expected_generation": device.descriptor["generation"],
                "path": str(device.workspace),
                "offset": 0,
                "limit": 100,
            }
            device.call("directory.list", discovery)
            device.call("directory.list", {**discovery, "path": str(denied)}, error="denied")
            for selection in [
                {"mode": "disabled"},
                {"mode": "filesystem", "grants": [{"path": str(readonly), "access": "read_write"}]},
                {"mode": "filesystem", "grants": [{"path": str(denied), "access": "read_only"}]},
            ]:
                device.call("session.open", request(device, selection, policy), error="invalid_params")
            device.open(policy)
            assert device.success("cat child-created") == "child"
            device.close()
            # Replacing an authorized pathname cannot grant a different directory.
            device.workspace.rename(root / "original")
            device.workspace.symlink_to(denied)
            device.call("session.open", request(device, policy=policy), error="unsupported")
            device.call("directory.list", discovery, error="internal_error")
        finally:
            device.shutdown()
    print(
        f"PASS filesystem+{mode} uid={user if user is not None else os.geteuid()}: ABI={boundary['landlock_abi']}, "
        "files, commands, truncation, links, metadata contract, discovery, ceilings, cleanup, source identity"
    )


def verify_discovery_identity(binary, mode="inherit"):
    """A root broker validates private bootstrap state before dropping to the Session UID."""
    with tempfile.TemporaryDirectory(prefix="a13n-landlock-identity-", dir="/var/tmp") as temporary:
        root = Path(temporary)
        private = root / "private"
        private.mkdir(mode=0o700)
        device = Device(
            binary,
            root,
            egress=mode,
            execution={"uid": 65534, "gid": 65534},
            sandbox={
                "mode": "filesystem",
                "grants": [{"path": str(root / "workspace"), "access": "read_write"}],
            },
            bootstrap_directory=private,
        )
        try:
            policy = {"destinations": {"mode": "allowlist", "hosts": []}} if mode == "controlled" else None
            device.open(policy)
            assert device.success("id -u").strip() == "65534"
            read(device, private / "envd.json", "private-bootstrap", error="denied")
            device.close()
            discovery = {
                "expected_device_id": device.descriptor["device_id"],
                "expected_generation": device.descriptor["generation"],
                "path": str(device.workspace),
                "offset": 0,
                "limit": 100,
            }
            device.call("directory.list", discovery)
            device.call("directory.list", {**discovery, "path": str(private)}, error="denied")
        finally:
            device.shutdown()
    print(f"PASS filesystem+{mode}: root broker, non-root Session/discovery, 0700 bootstrap directory")


def verify_unavailable(binary):
    """Emulate provider seccomp denials at each Landlock syscall, without fallback."""
    for syscall, stage in [(444, "ABI query"), (445, "path rule creation"), (446, "restriction installation")]:
        with tempfile.TemporaryDirectory(prefix="a13n-landlock-unavailable-") as temporary:
            root = Path(temporary)
            wrapper = root / "launcher"
            wrapper.write_text(f"""#!/usr/bin/env python3
import ctypes,os,sys
class Filter(ctypes.Structure):
 _fields_=[('code',ctypes.c_ushort),('jt',ctypes.c_ubyte),('jf',ctypes.c_ubyte),('k',ctypes.c_uint)]
class Program(ctypes.Structure):
 _fields_=[('length',ctypes.c_ushort),('filter',ctypes.POINTER(Filter))]
filters=(Filter*4)(Filter(0x20,0,0,0),Filter(0x15,0,1,{syscall}),Filter(0x06,0,0,0x50001),Filter(0x06,0,0,0x7fff0000))
program=Program(4,filters); libc=ctypes.CDLL(None)
assert libc.prctl(38,1,0,0,0)==0
assert libc.prctl(22,2,ctypes.byref(program))==0
os.execv({binary!r},[{binary!r},*sys.argv[1:]])
""")
            wrapper.chmod(0o755)
            device = Device(str(wrapper), root, egress="inherit", execution={})
            try:
                policy = {"mode": "filesystem", "grants": [{"path": str(device.workspace), "access": "read_write"}]}
                device.call("session.open", request(device, policy), error="unsupported")
                # The broker can reply before the worker flushes its diagnostic.
                expected = f"Landlock {stage} failed"
                log_path = Path(device.log.name)
                deadline = time.monotonic() + 5
                while True:
                    log = log_path.read_text()
                    if expected in log:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AssertionError(f"Missing {expected!r} in worker stderr. Log tail:\n{log[-4096:]}")
                    time.sleep(min(0.01, remaining))
                device.open()
                assert device.success("printf native-still-works") == "native-still-works"
                device.close()
            finally:
                device.shutdown()
        print(f"PASS denied Landlock {stage}: Session rejected, native Session remains usable")


def verify_symlinked_home(binary):
    with (
        tempfile.TemporaryDirectory(prefix="a13n-landlock-home-") as temporary,
        tempfile.TemporaryDirectory(prefix="a13n-landlock-home-", dir="/usr/local") as runtime_tree,
    ):
        root = Path(temporary)
        home = root / "home"
        home.symlink_to(runtime_tree)
        protected = Path(runtime_tree) / ".a13n"
        protected.mkdir()
        (protected / ".env").write_text("synthetic private bootstrap state")
        device = Device(binary, root, egress="inherit", execution={}, environment={"HOME": str(home)})
        try:
            policy = {"mode": "filesystem", "grants": [{"path": str(device.workspace), "access": "read_write"}]}
            device.call("session.open", request(device, policy), error="unsupported")
        finally:
            device.shutdown()
    print("PASS symlinked HOME into runtime read tree: filesystem Session rejected")


def verify_session_selection(binary):
    with tempfile.TemporaryDirectory(prefix="a13n-landlock-selection-") as temporary:
        root = Path(temporary)
        device = Device(binary, root, egress="inherit", execution={"uid": os.geteuid(), "gid": os.getegid()})
        try:
            device.open()
            device.success("printf persistent > marker")
            device.close()
            configuration = request(device, {"mode": "filesystem", "grants": []})
            device.call("session.open", configuration, error="unsupported")
            configuration["configuration"]["sandbox"]["grants"] = [
                {"path": str(device.workspace), "access": "read_only"},
            ]
            for commands in [True, False]:
                configuration["configuration"]["commands"] = commands
                selected = device.call("session.open", configuration)["descriptor"]
                assert selected["boundary"]["backend"] == "linux_landlock"
                assert ("shell.exec" in selected["available_methods"]) == commands
                device.session = selected["session_id"]
                assert device.call("environment.readiness", {"context": {"operation_id": "ready"}})["ready"]
                assert read(device, device.workspace / "marker", "read-marker")["text"] == "persistent"
                read(device, root / ".a13n" / ".env", "read-private", error="denied")
                if commands:
                    device.profile = selected["shell_profiles"][0]["profile_id"]
                    device.success("if printf denied > marker; then exit 1; fi")
                device.close()
            device.open()
            assert "BROKER_PRIVATE" in device.success("cat " + shlex.quote(str(root / ".a13n" / ".env")))
            assert device.descriptor["boundary"]["sandbox"]["mode"] == "disabled"
            device.close()
        finally:
            device.shutdown()
    print(
        "PASS per-Session filesystem selection: native default preserved, inaccessible cwd rejected, file-only worker enforced"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--egress-mode", choices=["inherit", "deny", "controlled"], default="inherit")
    arguments = parser.parse_args()
    binary = str(Path(arguments.binary).resolve())
    verify_filesystem(binary, mode=arguments.egress_mode)
    if os.geteuid() == 0:
        verify_discovery_identity(binary, mode=arguments.egress_mode)
    if os.geteuid() == 0 and arguments.egress_mode == "inherit":
        verify_filesystem(binary, user=65534)
        verify_symlinked_home(binary)
    if arguments.egress_mode == "inherit":
        verify_session_selection(binary)
        verify_unavailable(binary)

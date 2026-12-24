"""Native Sandbox journey through the existing Helm deployment, invoked by make k8s-smoke.

Only the scripted model is a fixture. Control, Worker, stores, Envd and Kubernetes run in the cluster.
"""

import argparse
import asyncio
import json
import re
import secrets
from collections import deque
from contextlib import asynccontextmanager, suppress

import httpx2

from scripts import k8s_local as k8s

from .api import Workspace, eventually, expect
from .scripted import ScriptedModel, tool_results

MODEL_SERVICE = "a13n-scripted-model"
MODEL_URL = f"http://{MODEL_SERVICE}:8000/v1"


def fixture_manifests(image: str, name: str) -> list[dict]:
    """Mount the shared fixture source into the Service image; never package test code in that image."""
    labels = {"a13n.dev/deployment-smoke": name}
    return [
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": name},
            "data": {
                filename: (k8s.ROOT / "dev/fixtures" / filename).read_text()
                for filename in ("scripted_model.py", "process.py")
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": name, "labels": labels},
            "spec": {
                "automountServiceAccountToken": False,
                "restartPolicy": "Never",
                "containers": [
                    {
                        "name": "model",
                        "image": image,
                        "imagePullPolicy": "Never",
                        "command": [
                            "python",
                            "-m",
                            "uvicorn",
                            "dev.fixtures.scripted_model:app",
                            "--host",
                            "0.0.0.0",
                            "--port",
                            "8000",
                        ],
                        "env": [{"name": "PYTHONPATH", "value": "/fixture"}],
                        "volumeMounts": [{"name": "source", "mountPath": "/fixture/dev/fixtures", "readOnly": True}],
                        "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8000}, "periodSeconds": 1},
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]},
                        },
                    }
                ],
                "volumes": [{"name": "source", "configMap": {"name": name}}],
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": MODEL_SERVICE},
            "spec": {"selector": labels, "ports": [{"port": 8000, "targetPort": 8000}]},
        },
    ]


@asynccontextmanager
async def port_forward(pod: str):
    process = await asyncio.create_subprocess_exec(
        "kubectl",
        "--context",
        k8s.CONTEXT,
        "-n",
        k8s.NAMESPACE,
        "port-forward",
        "--address",
        "127.0.0.1",
        f"pod/{pod}",
        ":8000",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert process.stdout is not None
    output = deque(maxlen=20)
    listening = asyncio.Event()
    port = None

    async def monitor() -> None:
        nonlocal port
        assert process.stdout is not None
        async for line in process.stdout:
            output.append(line.decode(errors="replace").rstrip())
            if match := re.fullmatch(rb"Forwarding from 127\.0\.0\.1:(\d+) -> 8000", line.strip()):
                port = int(match[1])
                listening.set()
        await process.wait()
        listening.set()

    reader = asyncio.create_task(monitor())
    try:
        try:
            await asyncio.wait_for(listening.wait(), 30)
        except TimeoutError:
            raise RuntimeError(f"Timed out opening {pod} port-forward: {list(output)}") from None
        if port is None or process.returncode is not None:
            raise RuntimeError(f"Port-forward exited ({process.returncode}): {list(output)}")
        yield port
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await asyncio.wait_for(process.wait(), 5)
        await reader


@asynccontextmanager
async def scripted_model(image: str):
    name = "a13n-smoke-" + secrets.token_hex(6)
    created = []
    try:
        for manifest in fixture_manifests(image, name):
            k8s.kubectl("create", "-f", "-", input_text=json.dumps(manifest))
            created.append(f"{manifest['kind']}/{manifest['metadata']['name']}")
        k8s.kubectl("wait", "--for=condition=Ready", f"pod/{name}", "--timeout=120s")
        # Only the test controls use a tunnel; Worker -> model and Worker -> Envd are direct.
        async with port_forward(name) as port:
            model = ScriptedModel(f"http://127.0.0.1:{port}")
            try:
                expect(await model.client.get("/healthz"), 200)
                yield model
            finally:
                await model.aclose()
    finally:
        for resource in reversed(created):
            k8s.kubectl("delete", resource, "--wait=true", "--timeout=60s")


async def retire(api: Workspace, identifier: str) -> None:
    path = f"/api/v1/environments/{identifier}"
    current = await api.client.get(path)
    row = expect(current, 200)
    if row["status"] not in {"deleted", "deleting"}:
        expect(await api.client.delete(path, headers={"if-match": current.headers["etag"]}), 202)

    async def deleted():
        return expect(await api.client.get(path), 200)["status"] == "deleted"

    await eventually(deleted, timeout=120)


async def journey(api: Workspace, model: ScriptedModel, image: str, model_key: str) -> None:
    namespace = json.loads(k8s.kubectl("get", "namespace", k8s.SANDBOX_NAMESPACE, "-o", "json", capture=True))
    assert namespace["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
    provider = expect(
        await api.client.post(
            "/api/v1/environment-providers",
            json={
                "type": "kubernetes",
                "name": "In-cluster",
                "config": {"cluster": "in-cluster", "namespace": k8s.SANDBOX_NAMESPACE},
            },
        ),
        201,
    )
    recipe = {
        "execution_container": "envd",
        "envd_launcher": "non_root",
        "connection": "direct",
        "pod_template": {
            "spec": {
                "restartPolicy": "Never",
                "containers": [
                    {"name": "envd", "image": image, "imagePullPolicy": "Never"},
                ],
            }
        },
    }
    template = expect(
        await api.client.post(
            "/api/v1/environment-templates",
            json={
                "name": "Native sandbox",
                "provider_id": provider["id"],
                "config": {"recipe": recipe},
            },
        ),
        201,
    )
    agent = await api.create_agent("Deployment smoke", model_key)
    await model.call(
        "shell_exec",
        {
            "command": "test $(id -u):$(id -g) = 1000:1000 && "
            "test \"$(awk '/^Uid:/{print $2}' /proc/1/status)\" = 1000 && "
            "test \"$(awk '/^NoNewPrivs:/{print $2}' /proc/self/status)\" = 1 && "
            "test -r /var/lib/a13n-envd/credential/token && "
            "echo cluster-direct-$((6 * 7)) > proof.txt"
        },
        call_id="call_write",
    )
    await model.call("view", {"alias": "workspace", "file_path": "proof.txt"}, call_id="call_read")
    await model.say("Verified direct Sandbox execution.")
    receipt = await api.start(
        agent,
        "Write and read the proof",
        options={
            "environment": {"mode": "fresh", "template_id": template["id"]},
            "execution": {"tools": {"mode": "inline", "foreground_wait_seconds": 60}},
        },
    )
    run_id = receipt["run"]["id"]
    identifier = receipt["run"]["environment_mounts"][0]["environment_id"]
    path = f"/api/v1/environments/{identifier}/kubernetes"
    try:
        run = await api.sealed(run_id, timeout=180)
        assert run["status"] == "completed", run["failure"]
        requests = await model.requests()
        assert len(requests) == 3
        assert "cluster-direct-42" in tool_results(requests[-1])[-1]
        native = expect(await api.client.get(f"{path}/diagnostics"), 200)["native"]
        assert native["connection"] == "direct" and native["envd"] == "previously_ready"
        references = [item["reference"] for item in native["resources"] if item["reference"]["disposition"] == "delete"]
        assert {ref["kind"] for ref in references} == {"Pod", "Secret"}
        pod = json.loads(
            k8s.kubectl("get", "pod", native["pod_name"], "-o", "json", capture=True, namespace=k8s.SANDBOX_NAMESPACE)
        )
        assert pod["metadata"]["uid"] == native["pod_uid"]
        assert pod["spec"]["serviceAccountName"] == "a13n-a13n-sandbox"
        assert pod["spec"]["automountServiceAccountToken"] is False
        container = pod["spec"]["containers"][0]
        assert container["image"] == image
        assert container["securityContext"]["runAsNonRoot"] is True
        assert container["securityContext"]["runAsUser"] == 1000
        logs = expect(await api.client.get(f"{path}/logs", params={"container": "envd", "tail_lines": 50}), 200)
        assert logs["pod_uid"] == native["pod_uid"] and logs["text"]
        await retire(api, identifier)
        for reference in references:
            assert not k8s.kubectl(
                "get",
                reference["kind"],
                reference["name"],
                "--ignore-not-found",
                "-o",
                "name",
                capture=True,
                namespace=k8s.SANDBOX_NAMESPACE,
            ).strip()
        print(
            f"{identifier}: deployed Worker executed shell + file read over direct Envd; diagnostics, logs and native retirement verified",
            flush=True,
        )
    except Exception:
        diagnostics = await api.client.get(f"{path}/diagnostics")
        print("Native diagnostics:", diagnostics.json().get("native", diagnostics.status_code), flush=True)
        raise
    finally:
        run = await api.run(run_id)
        if run["status"] in {"queued", "running"}:
            await api.interrupt(run_id)
            await api.sealed(run_id, timeout=60)
        await retire(api, identifier)


async def wait_for_public_readiness(client: httpx2.AsyncClient) -> None:
    """Wait for the kind NodePort to route to a ready Control Pod after rollout."""

    async def ready() -> bool:
        try:
            response = await client.get("/readyz", timeout=3)
        except httpx2.TransportError:
            return False
        if response.status_code == 503:
            return False
        expect(response, 200)
        return True

    await eventually(ready)


@asynccontextmanager
async def deployment_api(workspace_name: str):
    """Sign in once and provide an isolated workspace for the deployment journey."""
    admin = k8s.read_env(k8s.state_directory() / k8s.ADMIN_FILE)
    async with httpx2.AsyncClient(
        base_url=k8s.CONSOLE_URL, headers={"Origin": k8s.CONSOLE_URL}, trust_env=False, timeout=30
    ) as client:
        await wait_for_public_readiness(client)
        console = await client.get("/login")
        assert console.status_code == 200 and console.headers["content-type"].startswith("text/html")
        assert expect(await client.get("/api/v1/auth/configuration"), 200)["initialized"]
        login = expect(
            await client.post("/api/v1/auth/login", json={"email": admin["EMAIL"], "password": admin["PASSWORD"]}), 200
        )
        client.headers["X-CSRF-Token"] = login["csrf_token"]
        expect(await client.get("/api/v1/auth/session"), 200)
        organization = expect(await client.get("/api/v1/organizations"), 200)["items"][0]["id"]
        workspace = expect(
            await client.post(f"/api/v1/organizations/{organization}/workspaces", json={"name": workspace_name}), 201
        )
        client.headers["X-Workspace-ID"] = workspace["id"]
        yield Workspace(client, {"organization_id": organization, "workspace_id": workspace["id"]})


async def verify_same_image_upgrade(api: Workspace, model: ScriptedModel, deployment: dict, model_key: str) -> None:
    client = api.client
    before = expect(await client.get("/api/v1/auth/session"), 200)
    # Roll out new Pods without rebuilding/importing images or bootstrapping another administrator.
    await asyncio.to_thread(
        k8s.deploy,
        k8s.state_directory(),
        deployment["service_image"],
        "smoke-" + secrets.token_hex(6),
        None,
        environments=bool(deployment.get("sandbox_image")),
        browser_image=deployment.get("browser_image"),
    )
    release = json.loads(
        k8s.run(
            "helm", "--kube-context", k8s.CONTEXT, "-n", k8s.NAMESPACE, "status", "a13n", "-o", "json", capture=True
        )
    )
    assert release["version"] == 2 and release["info"]["status"] == "deployed", release
    k8s.kubectl("wait", "--for=condition=complete", "job/a13n-a13n-migrate-2", "--timeout=60s")
    await wait_for_public_readiness(client)
    after = expect(await client.get("/api/v1/auth/session"), 200)
    assert before["user"]["id"] == after["user"]["id"]
    if deployment.get("browser_image"):
        k8s.kubectl(
            "get",
            "rolebinding/a13n-a13n-browsers",
            "networkpolicy/a13n-a13n-browsers",
            namespace=k8s.BROWSER_NAMESPACE,
        )
        assert (
            k8s.kubectl(
                "auth",
                "can-i",
                "create",
                "statefulsets",
                "--as=system:serviceaccount:a13n-service:a13n-a13n",
                namespace=k8s.BROWSER_NAMESPACE,
                capture=True,
            ).strip()
            == "yes"
        )
    agent = await api.create_agent("Upgrade smoke", model_key)
    await model.say("Worker survived the upgrade.", to="[helm-upgrade]")
    receipt = await api.start(agent, "[helm-upgrade] Verify the upgraded worker")
    run = await api.sealed(receipt["run"]["id"], timeout=60)
    assert (run["status"], run["output"]) == ("completed", "Worker survived the upgrade."), run
    print("Helm revision 2: migration completed; the existing session and upgraded Worker still work", flush=True)


async def deployment_smoke(*, sandbox: bool = True, browser: bool = False, upgrade: bool = False) -> None:
    deployment = json.loads((k8s.state_directory() / "deployment.json").read_text())
    if sandbox and not deployment.get("sandbox_image"):
        raise RuntimeError("Run K8S_ENVIRONMENTS=1 make k8s-up first")
    if browser and not deployment.get("browser_image"):
        raise RuntimeError("Run K8S_BROWSERS=1 make k8s-up first")
    async with deployment_api("Kubernetes deployment smoke") as api:
        model_key = await api.create_model(MODEL_URL)
        if not (sandbox or browser or upgrade):
            return
        async with scripted_model(deployment["service_image"]) as model:
            if sandbox:
                await journey(api, model, deployment["sandbox_image"], model_key)
            if browser:
                from .deployed_browser import journey as browser_journey

                await browser_journey(api, model, deployment["browser_namespace"], model_key)
            if upgrade:
                await verify_same_image_upgrade(api, model, deployment, model_key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--without-sandbox", action="store_true")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--upgrade", action="store_true")
    args = parser.parse_args()
    asyncio.run(deployment_smoke(sandbox=not args.without_sandbox, browser=args.browser, upgrade=args.upgrade))


if __name__ == "__main__":
    main()

"""The chart must render valid Service deployments, and the kind launcher must keep credentials safe across reruns."""

import base64
import copy
import json
import os
import shutil
import stat
import subprocess
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import yaml

from scripts import k8s_local as k8s

CHART = k8s.ROOT / "deploy/kubernetes/helm/a13n-service"
helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


@pytest.mark.parametrize(
    "component,changed_path,reuse",
    [
        ("a13n-service", "frontend/apps/a13n-console/src/routes/app.test.tsx", True),
        ("a13n-service", "frontend/packages/a13n-ui/tests/fixtures/samples.json", True),
        ("a13n-service", "frontend/packages/a13n-ui/test-durations.json", True),
        ("a13n-service", "packages/a13n-service/tests/test_main.py", True),
        ("a13n-service", "packages/a13n-harness/tests/conftest.py", True),
        ("a13n-service", "frontend/apps/a13n-console/src/routes/app.tsx", False),
        ("a13n-service", "frontend/patches/package.patch", False),
        ("a13n-service", "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py", False),
        ("browser", "frontend/apps/a13n-console/src/routes/app.tsx", True),
        ("browser", ".dockerignore", False),
        ("browser", "packages/a13n-harness/a13n_harness/capabilities/browser/randr.py", False),
    ],
)
def test_development_image_provenance_uses_the_real_git_diff(tmp_path, monkeypatch, component, changed_path, reuse):
    repo = tmp_path

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    git("commit", "--allow-empty", "-m", "development image revision")
    revision = git("rev-parse", "HEAD")
    test_path = repo / "frontend/apps/a13n-console/src/side.test.ts"
    test_path.parent.mkdir(parents=True)
    test_path.write_text("mixed or test-only change")
    path = repo / changed_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed input")
    git("add", ".")
    git("commit", "-m", "checkout revision")
    digest = "sha256:" + "f" * 64
    recorded_run = k8s.run

    def run(*args, capture):
        if args[0] == "git":
            return recorded_run(*args, capture=capture)
        if args[-1] == "--raw":
            return json.dumps({"manifests": [{"digest": digest, "platform": {"os": "linux", "architecture": "amd64"}}]})
        return json.dumps({"config": {"Labels": {"org.opencontainers.image.revision": revision}}})

    monkeypatch.setattr(k8s, "ROOT", repo)
    monkeypatch.setattr(k8s, "run", run)
    image = "a13n-browser" if component == "browser" else component
    assert k8s.development_image(component) == (f"ghcr.io/converge-ai-labs/{image}@{digest}" if reuse else "")


def fresh():
    return k8s.credentials({}, {}, retained=False)


LOCAL = ("-f", str(k8s.ROOT / "deploy/kubernetes/helm/values-local.yaml"))
# A cluster outside kind: an S3 bucket behind an HTTPS origin.
EXTERNAL = (
    *("--set", "objects.backend=s3", "--set", "objects.bucket=agents"),
    *("--set", "publicUrl=https://agents.example.com"),
)
_PREWARM_RENDER_ARGS: tuple[tuple[str, ...], ...] = (
    LOCAL,
    EXTERNAL,
    (*EXTERNAL, "--set", "objects.addressingStyle=auto"),
    (*EXTERNAL, "--set", "objects.addressingStyle=path"),
    (*EXTERNAL, "--set", "objects.addressingStyle=virtual"),
    (*EXTERNAL, "--set", "objects.cleanupMaxPoolConnections=2"),
    (*EXTERNAL, "--set", "objects.cleanupMaxPoolConnections=0"),
    (*EXTERNAL, "--set", "objects.cleanupMaxPoolConnections=1025"),
    (*EXTERNAL, "--set", f"image.digest=sha256:{'a' * 64}", "--set", "image.tag=ignored"),
    ("--set", "image.digest=sha256:invalid"),
    (*LOCAL, "--namespace", "beta", "--set", "metrics.podMonitor.enabled=true"),
    (*LOCAL, "--set", "metrics.podMonitor.enabled=true", "--set", "metrics.enabled=false"),
    (*EXTERNAL, "--set", "roles.worker.autoscaling.enabled=true"),
    (),
    ("--set", "terminationGracePeriodSeconds=300"),
    (*EXTERNAL, "--set", "serviceAccount.name=custom-runtime"),
    (*EXTERNAL, "--set-string", "serviceAccount.name=true"),
    (*EXTERNAL, "--set", "serviceAccount.create=false", "--set", "serviceAccount.name=existing-runtime"),
    (
        "--set",
        "kubernetesEnvironments.enabled=true",
        "--set",
        "kubernetesEnvironments.namespace=default",
        "--set",
        "kubernetesEnvironments.allowPlaintextEnvd=true",
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
    ),
    (
        "--set",
        "kubernetesEnvironments.enabled=true",
        "--set",
        "kubernetesEnvironments.namespace=sandboxes",
        "--set",
        "kubernetesEnvironments.allowPlaintextEnvd=true",
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
    ),
    (*LOCAL, "--set-string", "service.labels.owner=platform"),
    (
        *EXTERNAL,
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
        "--set",
        "roles.control.autoscaling.enabled=true",
        "--set",
        "monitoring.vmagent.remoteWriteBearerTokenSecret.name=write-token",
        "--set",
        "monitoring.vmagent.remoteWriteCASecret.name=write-ca",
    ),
    (
        *EXTERNAL,
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
        "--set",
        "monitoring.deploymentPreset.enabled=true",
        "--set",
        "monitoring.deploymentPreset.workspaceIds[0]=ws_allowed",
        "--set",
        "monitoring.deploymentPreset.queryEndpoint=https://query.example.com",
        "--set",
        "monitoring.deploymentPreset.queryBearerTokenSecret.name=query-token",
    ),
    (*EXTERNAL, "--set", "monitoring.vmagent.enabled=true"),
    (
        *EXTERNAL,
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
        "--set",
        "monitoring.vmagent.remoteWriteUrl=http://user:password@metrics/write",
    ),
    (
        *EXTERNAL,
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
        "--set",
        "monitoring.vmagent.remoteWriteUrl=http://metrics/write?token=secret",
    ),
    (*EXTERNAL, "--set", "monitoring.deploymentPreset.enabled=true"),
    (
        *EXTERNAL,
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
    ),
    (*LOCAL, "-f", str(k8s.ROOT / "deploy/kubernetes/helm/values-environments-smoke.yaml")),
    (
        *LOCAL,
        "--namespace",
        "service",
        "--kube-version",
        "1.34.0",
        "--set",
        "kubernetesBrowsers.enabled=true,kubernetesBrowsers.namespace=browsers",
    ),
    (*LOCAL, "--kube-version", "1.31.0"),
    (*LOCAL, "--kube-version", "1.31.0", "--set", "kubernetesBrowsers.enabled=true"),
)
_RENDER_LOCK = threading.Lock()
_RENDER_CACHE: dict[tuple[str, tuple[str, ...]], tuple[list[dict] | None, subprocess.CalledProcessError | None]] = {}


def _render_uncached(
    release: str, arguments: tuple[str, ...]
) -> tuple[list[dict] | None, subprocess.CalledProcessError | None]:
    try:
        output = subprocess.run(
            ["helm", "template", release, str(CHART), *arguments],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        return None, exc
    return [document for document in yaml.safe_load_all(output) if document], None


def _render_cached(release: str, arguments: tuple[str, ...]) -> list[dict]:
    key = (release, arguments)
    with _RENDER_LOCK:
        cached = _RENDER_CACHE.get(key)
    if cached is None:
        cached = _render_uncached(release, arguments)
        with _RENDER_LOCK:
            _RENDER_CACHE[key] = cached
    documents, error = cached
    if error is not None:
        raise error
    assert documents is not None
    return documents


@pytest.fixture(scope="module", autouse=True)
def _prewarm_helm_renders(request: pytest.FixtureRequest) -> None:
    if shutil.which("helm") is None:
        return
    module_path = os.path.realpath(__file__)
    selected = sum(1 for item in request.session.items if os.path.realpath(item.path) == module_path)
    if selected < 4:
        return
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {args: pool.submit(_render_uncached, "a13n", args) for args in _PREWARM_RENDER_ARGS}
        for args, future in futures.items():
            result = future.result()
            with _RENDER_LOCK:
                _RENDER_CACHE[("a13n", args)] = result


def render(*arguments: str, release: str = "a13n") -> list[dict]:
    return copy.deepcopy(_render_cached(release, arguments))


@helm
@pytest.mark.parametrize(
    "arguments,backend,public_url",
    [(LOCAL, "local", "http://127.0.0.1:8080"), (EXTERNAL, "s3", "https://agents.example.com")],
)
def test_rendered_configuration_and_generated_secret_are_valid_settings(
    arguments, backend, public_url, tmp_path, monkeypatch
):
    # Tooling CI installs only the root workspace; the full workspace validates against the real settings model.
    settings_module = pytest.importorskip("a13n_service.settings")
    crypto = pytest.importorskip("a13n_service.infra.crypto")
    config = next(d for d in render(*arguments) if d["kind"] == "ConfigMap")["data"]["service.toml"]
    path = tmp_path / "service.toml"
    path.write_text(config)
    for name in [name for name in os.environ if name.startswith("A13N_")]:
        monkeypatch.delenv(name)
    for name, value in fresh()[k8s.SERVICE_SECRET].items():
        monkeypatch.setenv(name, value)
    settings = settings_module.load_settings(path)
    crypto.KeyRing(active_key_id=settings.encryption.active_key_id, keys=settings.encryption.keys)
    assert settings.database.auto_migrate is False
    assert settings.objects.backend == backend
    assert settings.server.public_url == public_url
    assert settings.server.control_url == "http://a13n-a13n-control:8000"
    assert settings.objects.addressing_style is None


@helm
def test_control_url_override_preserves_public_url():
    documents = render(*LOCAL, "--set-string", "controlUrl=https://control.example.com")
    config = next(d for d in documents if d["kind"] == "ConfigMap")["data"]["service.toml"]
    server = tomllib.loads(config)["server"]
    assert server["control_url"] == "https://control.example.com"
    assert server["public_url"] == "http://127.0.0.1:8080"


@helm
@pytest.mark.parametrize("style", ["auto", "path", "virtual"])
def test_s3_addressing_style_reaches_service_configuration(style):
    import tomllib

    settings_module = pytest.importorskip("a13n_service.settings")
    documents = render(*EXTERNAL, "--set", f"objects.addressingStyle={style}")
    config = next(d for d in documents if d["kind"] == "ConfigMap")["data"]["service.toml"]
    settings = settings_module.Settings.model_validate(tomllib.loads(config))
    assert settings.objects.effective_addressing_style == style


@helm
@pytest.mark.parametrize("size", [4, 2])
def test_reserved_cleanup_pool_reaches_service_configuration(size):
    arguments = () if size == 4 else ("--set", f"objects.cleanupMaxPoolConnections={size}")
    config = next(d for d in render(*EXTERNAL, *arguments) if d["kind"] == "ConfigMap")["data"]["service.toml"]
    objects = tomllib.loads(config)["objects"]
    assert objects["max_pool_connections"] == 32
    assert objects["cleanup_max_pool_connections"] == size


@helm
@pytest.mark.parametrize("size", [0, 1025])
def test_invalid_cleanup_pool_is_rejected(size):
    with pytest.raises(subprocess.CalledProcessError):
        render(*EXTERNAL, "--set", f"objects.cleanupMaxPoolConnections={size}")


@helm
def test_roles_share_one_image_and_start_after_the_migration_job():
    documents = render(*LOCAL)
    deployments = {d["metadata"]["name"]: d for d in documents if d["kind"] == "Deployment"}
    job = next(d for d in documents if d["kind"] == "Job")
    service = [deployments["a13n-a13n-control"], deployments["a13n-a13n-worker"], job]
    pods = [d["spec"]["template"]["spec"] for d in service]
    assert {c["image"] for pod in pods for c in pod["containers"] + pod.get("initContainers", [])} == {
        "a13n-service:local"
    }
    assert all(pod["enableServiceLinks"] is False for pod in pods)
    migration = job["spec"]["template"]["spec"]["containers"][0]
    assert migration["args"][-1] == "migrate"
    assert all(entry["name"] != "A13N_DATABASE__AUTO_MIGRATE" for entry in migration.get("env", []))
    for role in ("control", "worker"):
        pod = deployments[f"a13n-a13n-{role}"]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        assert container["args"][-2:] == ["--role", role]
        env = {entry["name"]: entry.get("value") for entry in container.get("env", [])}
        assert env.get("A13N_DATABASE__AUTO_MIGRATE") == ("false" if role == "control" else None)
        assert "migrate --check" in pod["initContainers"][0]["args"][0]
    assert set(deployments) == {"a13n-a13n-control", "a13n-a13n-worker"}
    control = next(d for d in documents if d["kind"] == "Service" and d["metadata"]["name"] == "a13n-a13n-control")
    assert control["spec"]["type"] == "NodePort" and control["spec"]["ports"][0]["nodePort"] == 30080


@helm
def test_digest_overrides_tag_for_all_service_containers():
    digest = "sha256:" + "a" * 64
    documents = render(*EXTERNAL, "--set", f"image.digest={digest}", "--set", "image.tag=ignored")
    images = []
    for document in documents:
        if document["kind"] in {"Deployment", "Job"}:
            pod = document["spec"]["template"]["spec"]
            images.extend(c["image"] for c in pod["containers"] + pod.get("initContainers", []))
    assert len(images) == 5
    assert set(images) == {f"ghcr.io/converge-ai-labs/a13n-service@{digest}"}


@helm
def test_invalid_digest_is_rejected():
    with pytest.raises(subprocess.CalledProcessError):
        render("--set", "image.digest=sha256:invalid")


@helm
def test_every_service_pod_serves_metrics_on_its_own_port():
    documents = render(*LOCAL)
    deployments = {d["metadata"]["name"]: d for d in documents if d["kind"] == "Deployment"}
    for role in ("control", "worker"):
        template = deployments[f"a13n-a13n-{role}"]["spec"]["template"]
        container = template["spec"]["containers"][0]
        assert {"name": "A13N_TELEMETRY__METRICS_PORT", "value": "9464"} in container["env"]
        assert {"name": "metrics", "containerPort": 9464} in container["ports"]
        assert template["metadata"]["annotations"]["prometheus.io/port"] == "9464"
    # The API Service exposes only the API.
    service = next(d for d in documents if d["kind"] == "Service" and d["metadata"]["name"] == "a13n-a13n-control")
    assert [port["name"] for port in service["spec"]["ports"]] == ["http"]
    assert not any(d["kind"] == "PodMonitor" for d in documents)


@helm
def test_podmonitor_labels_processes_by_shared_deployment_and_independent_role():
    documents = render(*LOCAL, "--namespace", "beta", "--set", "metrics.podMonitor.enabled=true")
    monitor = next(d for d in documents if d["kind"] == "PodMonitor")
    assert monitor["spec"]["jobLabel"] == "app.kubernetes.io/name"
    assert monitor["spec"]["selector"]["matchLabels"]["app.kubernetes.io/instance"] == "a13n"
    endpoint = monitor["spec"]["podMetricsEndpoints"][0]
    assert endpoint["port"] == "metrics" and endpoint["path"] == "/metrics"
    assert endpoint["relabelings"] == [
        {"targetLabel": "deployment", "replacement": "beta/a13n"},
        {
            "sourceLabels": ["__meta_kubernetes_pod_label_app_kubernetes_io_component"],
            "targetLabel": "role",
        },
    ]
    disabled = render(*LOCAL, "--set", "metrics.podMonitor.enabled=true", "--set", "metrics.enabled=false")
    assert not any(d["kind"] == "PodMonitor" for d in disabled)


@helm
def test_service_containers_write_only_temporary_files_and_local_objects():
    for document in render(*LOCAL):
        if document["kind"] not in {"Deployment", "Job"}:
            continue
        pod = document["spec"]["template"]["spec"]
        assert {"name": "tmp", "emptyDir": {}} in pod["volumes"]
        for container in pod["containers"] + pod.get("initContainers", []):
            assert container["securityContext"]["readOnlyRootFilesystem"] is True
            writable = {m["mountPath"] for m in container["volumeMounts"] if not m.get("readOnly")}
            assert writable == {"/tmp", "/app/var/objects"}


@helm
def test_each_role_tolerates_one_disruption_and_autoscales_only_when_enabled():
    def objects(*arguments: str) -> dict[tuple[str, str], dict]:
        return {(d["kind"], d["metadata"]["name"]): d for d in render(*EXTERNAL, *arguments)}

    fixed = objects()
    autoscaled = objects("--set", "roles.worker.autoscaling.enabled=true")
    for role in ("control", "worker"):
        name = f"a13n-a13n-{role}"
        budget = fixed["PodDisruptionBudget", name]["spec"]
        assert budget["maxUnavailable"] == 1
        assert budget["selector"] == fixed["Deployment", name]["spec"]["selector"]
    assert [name for kind, name in fixed if kind == "HorizontalPodAutoscaler"] == []
    assert [name for kind, name in autoscaled if kind == "HorizontalPodAutoscaler"] == ["a13n-a13n-worker"]
    target = autoscaled["HorizontalPodAutoscaler", "a13n-a13n-worker"]["spec"]["scaleTargetRef"]
    assert target == {"apiVersion": "apps/v1", "kind": "Deployment", "name": "a13n-a13n-worker"}
    # The autoscaler owns the worker count; a fixed count would reset it on every upgrade.
    assert "replicas" not in autoscaled["Deployment", "a13n-a13n-worker"]["spec"]
    assert autoscaled["Deployment", "a13n-a13n-control"]["spec"]["replicas"] == 1


@helm
def test_s3_objects_require_a_bucket():
    result = subprocess.run(
        ["helm", "template", "a13n", str(CHART), "--set", "objects.backend=s3"], capture_output=True, text=True
    )
    assert result.returncode != 0 and "objects.bucket is required" in result.stderr


@helm
@pytest.mark.parametrize("seconds", [None, 300])
def test_shutdown_grace_applies_to_both_roles(seconds):
    arguments = () if seconds is None else ("--set", f"terminationGracePeriodSeconds={seconds}")
    deployments = [d for d in render(*arguments) if d["kind"] == "Deployment"]
    assert len(deployments) == 2
    for deployment in deployments:
        assert deployment["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] == (seconds or 420)


@helm
@pytest.mark.parametrize(
    "arguments,account_name,created",
    [
        ((), "a13n-a13n", True),
        (("--set", "serviceAccount.name=custom-runtime"), "custom-runtime", True),
        (("--set-string", "serviceAccount.name=true"), "true", True),
        (
            ("--set", "serviceAccount.create=false", "--set", "serviceAccount.name=existing-runtime"),
            "existing-runtime",
            False,
        ),
    ],
)
def test_runtime_identity_is_consistent_across_roles_and_migrations(arguments, account_name, created):
    documents = render(*EXTERNAL, *arguments)
    accounts = [d for d in documents if d["kind"] == "ServiceAccount"]
    assert [d["metadata"]["name"] for d in accounts] == ([account_name] if created else [])
    workloads = [d for d in documents if d["kind"] in {"Deployment", "Job"}]
    assert len(workloads) == 3
    for workload in workloads:
        pod = workload["spec"]["template"]["spec"]
        assert pod["serviceAccountName"] == account_name
        assert pod["automountServiceAccountToken"] is False
    if not created:
        # This combination leaves identities, secrets and persistent storage outside the workload release.
        assert not {d["kind"] for d in documents} & {"Secret", "PersistentVolumeClaim", "Role", "RoleBinding"}


@helm
@pytest.mark.parametrize("namespace", ["default", "sandboxes"])
def test_kubernetes_environments_project_credentials_only_to_runtime_containers(namespace):
    documents = render(
        "--set",
        "kubernetesEnvironments.enabled=true",
        "--set",
        f"kubernetesEnvironments.namespace={namespace}",
        "--set",
        "kubernetesEnvironments.allowPlaintextEnvd=true",
        "--set",
        "monitoring.vmagent.enabled=true",
        "--set",
        "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
    )
    role = next(d for d in documents if d["kind"] == "Role")
    binding = next(d for d in documents if d["kind"] == "RoleBinding")
    assert role["metadata"]["namespace"] == namespace
    assert binding["metadata"]["namespace"] == namespace
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": "a13n-a13n", "namespace": "default"}]
    assert all("*" not in rule["verbs"] and "pods/exec" not in rule["resources"] for rule in role["rules"])
    sandbox = next(d for d in documents if d["kind"] == "ServiceAccount" and d["metadata"]["name"].endswith("-sandbox"))
    assert sandbox["metadata"]["namespace"] == namespace
    assert sandbox["automountServiceAccountToken"] is False
    for workload in [d for d in documents if d["kind"] in {"Deployment", "Job"}]:
        pod = workload["spec"]["template"]["spec"]
        if workload["metadata"]["name"].endswith(("-postgres", "-redis")):
            continue
        assert pod["automountServiceAccountToken"] is False
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            mounted = any(v["name"] == "kubernetes-api" for v in container.get("volumeMounts", []))
            assert mounted == (workload["kind"] == "Deployment" and container["name"] in {"service", "writer"})
        projected = [v for v in pod["volumes"] if v["name"] == "kubernetes-api"]
        assert bool(projected) == (workload["kind"] == "Deployment")
        if projected:
            assert projected[0]["projected"]["sources"][0]["serviceAccountToken"]["expirationSeconds"] == 3600
    config = next(d for d in documents if d["kind"] == "ConfigMap" and "service.toml" in d["data"])
    profile = tomllib.loads(config["data"]["service.toml"])["environments"]["kubernetes_clusters"]["in-cluster"]
    assert profile == {
        "authentication": "in_cluster",
        "namespaces": [namespace],
        "ownership_id": "a13n-a13n",
        "sandbox_service_account": "a13n-a13n-sandbox",
        "allow_plaintext_envd": True,
    }


@helm
def test_extra_service_labels_do_not_change_workloads_or_selectors():
    plain = render(*LOCAL)
    labeled = render(*LOCAL, "--set-string", "service.labels.owner=platform")
    service = next(d for d in labeled if d["kind"] == "Service" and d["metadata"]["name"] == "a13n-a13n-control")
    assert service["metadata"].pop("labels") == {"owner": "platform"}
    assert labeled == plain


@helm
@pytest.mark.parametrize(
    "values,field",
    [
        ({"controlUrl": "redis://control.example.com"}, "controlUrl"),
        ({"terminationGracePeriodSeconds": 0}, "terminationGracePeriodSeconds"),
        ({"terminationGracePeriodSeconds": 1.5}, "terminationGracePeriodSeconds"),
        ({"serviceAccount": {"create": False}}, "name"),
        ({"serviceAccount": {"name": "invalid/account"}}, "name"),
        (
            {
                "serviceAccount": {
                    "create": False,
                    "name": "existing",
                    "annotations": {"example.com/identity": "ignored"},
                }
            },
            "annotations",
        ),
        ({"service": {"labels": {"owner": "bad/value"}}}, "labels"),
        ({"service": {"labels": {"owner": 123}}}, "labels"),
    ],
)
def test_invalid_delivery_settings_fail_before_installation(values, field, tmp_path):
    path = tmp_path / "values.yaml"
    path.write_text(yaml.safe_dump(values))
    result = subprocess.run(["helm", "template", "a13n", str(CHART), "-f", str(path)], capture_output=True, text=True)
    assert result.returncode != 0 and field in result.stderr


def test_first_start_generates_random_credentials():
    first, second = fresh(), fresh()
    service = first[k8s.SERVICE_SECRET]
    keys = json.loads(service["A13N_ENCRYPTION__KEYS"])
    assert len(base64.b64decode(keys[service["A13N_ENCRYPTION__ACTIVE_KEY_ID"]], validate=True)) == 32
    assert first != second


@pytest.mark.parametrize("source", ["local", "remote", "both"])
def test_restart_reuses_credentials(source):
    original = fresh()
    local = original if source in {"local", "both"} else {}
    remote = original if source in {"remote", "both"} else {}
    assert k8s.credentials(local, remote, retained=True) == original


def test_conflicting_credentials_do_not_overwrite_cluster():
    with pytest.raises(ValueError, match="differ"):
        k8s.credentials(fresh(), fresh(), retained=True)


def test_existing_data_never_gets_new_credentials():
    with pytest.raises(ValueError, match="Existing PVCs"):
        k8s.credentials({}, {}, retained=True)


def test_partial_credentials_never_generate_replacement_key():
    values = fresh()
    del values[k8s.SERVICE_SECRET]
    with pytest.raises(ValueError, match="Incomplete"):
        k8s.credentials(values, {}, retained=False)


@pytest.mark.parametrize(
    "keys,active",
    [
        ('{"primary":"REPLACE_BASE64_32_BYTE_KEY"}', "primary"),
        ('{"primary":"' + base64.b64encode(b"short").decode() + '"}', "primary"),
        ('{"other":"' + base64.b64encode(bytes(32)).decode() + '"}', "primary"),
        ("not-json", "primary"),
        ('["primary"]', "primary"),
    ],
)
def test_invalid_key_ring_is_rejected_without_echoing_it(keys, active):
    values = fresh()
    values[k8s.SERVICE_SECRET]["A13N_ENCRYPTION__KEYS"] = keys
    values[k8s.SERVICE_SECRET]["A13N_ENCRYPTION__ACTIVE_KEY_ID"] = active
    with pytest.raises(ValueError) as caught:
        k8s.credentials(values, {}, retained=False)
    assert keys not in str(caught.value)


def test_database_password_mismatch_is_rejected():
    values = fresh()
    values[k8s.POSTGRES_SECRET]["POSTGRES_PASSWORD"] = "different"
    with pytest.raises(ValueError, match="matching local database"):
        k8s.credentials(values, {}, retained=True)


def test_administrator_is_generated_once_for_fresh_data(tmp_path):
    admin = k8s.administrator(tmp_path, "owner@example.com", retained=False)
    assert admin is not None and admin["EMAIL"] == "owner@example.com" and len(admin["PASSWORD"]) >= 12
    assert stat.S_IMODE((tmp_path / k8s.ADMIN_FILE).stat().st_mode) == 0o600
    assert k8s.administrator(tmp_path, "different@example.com", retained=True) == admin


def test_existing_data_without_administrator_record_is_not_bootstrapped(tmp_path):
    assert k8s.administrator(tmp_path, "owner@example.com", retained=True) is None
    with pytest.raises(ValueError, match="email"):
        k8s.administrator(tmp_path, "not an email", retained=False)


@pytest.mark.parametrize("failed_secret", list(k8s.SECRET_FILES))
def test_secret_creation_retry_preserves_files_and_recovers_partial_cluster(tmp_path, monkeypatch, failed_secret):
    remote = {}
    fail = True

    def kubectl(*args, capture=False, input_text=None):
        if args[:2] == ("get", "secret"):
            values = remote.get(args[2])
            return (
                json.dumps({"data": {k: base64.b64encode(v.encode()).decode() for k, v in values.items()}})
                if values
                else ""
            )
        if args[:2] == ("get", "pvc"):
            return json.dumps({"items": []})
        assert args == ("create", "-f", "-") and isinstance(input_text, str)
        manifest = json.loads(input_text)
        name = manifest["metadata"]["name"]
        if name == failed_secret and fail:
            raise RuntimeError("simulated interruption")
        assert name not in remote
        remote[name] = manifest["stringData"]
        return ""

    monkeypatch.setattr(k8s, "kubectl", kubectl)
    with pytest.raises(RuntimeError, match="interruption"):
        k8s.prepare(tmp_path)
    names = [*k8s.SECRET_FILES.values(), k8s.ADMIN_FILE]
    files = {name: (tmp_path / name).read_bytes() for name in names}
    fail = False
    first = k8s.prepare(tmp_path)
    assert k8s.prepare(tmp_path) == first
    assert len(remote) == 2
    for name, original in files.items():
        assert (tmp_path / name).read_bytes() == original
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "returncode,stderr,expected",
    [(0, "", True), (3, "Bootstrap refused: the Service is already initialized", False)],
)
def test_bootstrap_reports_creation_or_existing_initialization(monkeypatch, returncode, stderr, expected):
    calls = []

    def fake(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, returncode, "", stderr)

    monkeypatch.setattr(k8s.subprocess, "run", fake)
    assert k8s.bootstrap({"EMAIL": "owner@example.com", "PASSWORD": "secret-password"}) is expected
    args, kwargs = calls[0]
    assert "secret-password" not in args and kwargs["input"] == "secret-password\n"
    assert args[:3] == ["kubectl", "--context", k8s.CONTEXT]
    assert args[-3:] == ["--email", "owner@example.com", "--password-stdin"]


def test_bootstrap_failure_does_not_disclose_output(monkeypatch):
    monkeypatch.setattr(
        k8s.subprocess, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 1, "secret", "secret")
    )
    with pytest.raises(RuntimeError) as caught:
        k8s.bootstrap({"EMAIL": "owner@example.com", "PASSWORD": "secret"})
    assert "secret" not in str(caught.value)


def test_failed_captured_command_does_not_disclose_secrets(monkeypatch):
    monkeypatch.setattr(k8s.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1, "secret", "secret"))
    with pytest.raises(RuntimeError) as caught:
        k8s.run("kubectl", "create", capture=True, input_text="secret")
    assert "secret" not in str(caught.value)


# Build mode and the sandbox option interact; exercise both sandbox states for
# each mode, alternating the independent existing-cluster branch.
@pytest.mark.parametrize(
    "existing,environments,build_mode",
    [
        (False, False, "local"),
        (True, True, "local"),
        (True, False, "prebuilt"),
        (False, True, "prebuilt"),
        (False, False, "gha"),
        (True, True, "gha"),
    ],
)
def test_startup_builds_loads_and_waits_before_bootstrapping(
    tmp_path, monkeypatch, capsys, existing, environments, build_mode
):
    prebuilt = build_mode == "prebuilt"
    monkeypatch.setenv("K8S_BUILD_CACHE", "gha" if build_mode == "gha" else "")
    commands = []

    def run(*args, **kwargs):
        commands.append(args)
        if args[:3] == ("docker", "image", "inspect"):
            return "sha256:" + "a" * 64 + "\n"
        if args[:3] == ("kind", "get", "clusters"):
            return "a13n-local\n" if existing else ""
        if args[:3] == ("kind", "get", "nodes"):
            return "a13n-local-control-plane\n"
        if args[:2] == ("docker", "inspect"):
            return json.dumps(
                [{"HostConfig": {"PortBindings": {"30080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]}}}]
            )
        return ""

    for variable, image in (("K8S_SERVICE_IMAGE", "a13n-service:ci"), ("K8S_SANDBOX_IMAGE", "a13n-sandbox:ci")):
        if prebuilt:
            monkeypatch.setenv(variable, image)
        else:
            monkeypatch.delenv(variable, raising=False)
    admin = {"EMAIL": "owner@example.com", "PASSWORD": "secret-password"}
    monkeypatch.setattr(k8s, "run", run)
    monkeypatch.setattr(k8s.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(k8s, "prepare", lambda path: commands.append(("prepare",)) or admin)
    monkeypatch.setattr(k8s, "bootstrap", lambda selected: commands.append(("bootstrap", selected["EMAIL"])) or True)
    k8s.start(tmp_path, environments=environments)
    content_tagged = build_mode != "local"
    builds = [c for c in commands if c[:2] == ("docker", "tag" if content_tagged else "build")]
    builds.sort(key=lambda c: "a13n-service" not in " ".join(c))
    assert not any(c[:2] == ("docker", "build" if content_tagged else "tag") for c in commands)
    if build_mode == "gha":
        cached_builds = [c for c in commands if c[:3] == ("docker", "buildx", "build")]
        assert len(cached_builds) == (2 if environments else 1)
        for c in cached_builds:
            scope = "ci-service" if "a13n-service" in " ".join(c) else "service-e2e-sandbox"
            assert "--load" in c
            assert f"type=gha,version=2,scope={scope}" in c
            assert "--cache-to" not in c  # Container and Service E2E CI own these caches.
    load = next(c for c in commands if c[:3] == ("kind", "load", "docker-image") and c[3].startswith("a13n-service:"))
    helm = next(c for c in commands if c[0] == "helm")
    assert len(builds) == (2 if environments else 1)
    assert ("deploy/kubernetes/helm/values-environments-smoke.yaml" in helm) is environments
    deployment = json.loads((tmp_path / "deployment.json").read_text())
    if environments:
        sandbox = builds[1][-1] if content_tagged else builds[1][builds[1].index("-t") + 1]
        assert deployment["sandbox_image"] == sandbox
        assert ("kind", "load", "docker-image", sandbox, "--name", k8s.CLUSTER) in commands
    else:
        assert deployment["sandbox_image"] is None
    image = builds[0][-1] if content_tagged else builds[0][builds[0].index("-t") + 1]
    assert image in load
    assert "--wait" in helm and "--kube-context" in helm and k8s.NAMESPACE in helm
    assert f"image.tag={image.split(':')[1]}" in helm
    assert any(arg.startswith("podAnnotations.a13n-local-rollout=local-") for arg in helm)
    order = [commands.index(c) for c in (("prepare",), builds[0], load, helm, ("bootstrap", "owner@example.com"))]
    assert order == sorted(order)
    assert any(c[:3] == ("kind", "create", "cluster") for c in commands) != existing
    output = capsys.readouterr().out
    assert "owner@example.com" in output and "secret-password" not in output
    if prebuilt:
        first_rollout = next(arg for arg in helm if arg.startswith("podAnnotations.a13n-local-rollout="))
        commands.clear()
        k8s.start(tmp_path, environments=environments)
        assert json.loads((tmp_path / "deployment.json").read_text()) == deployment
        second_helm = next(c for c in commands if c[0] == "helm")
        assert first_rollout not in second_helm
        assert f"image.tag={image.split(':')[1]}" in second_helm


@pytest.mark.parametrize("failure", [None, "sandbox-build", "sandbox-load", "deploy"])
def test_startup_joins_sandbox_before_publishing_state(tmp_path, monkeypatch, failure):
    sandbox_started = Event()
    deployed = Event()
    sandbox_finished = Event()
    loaded = []

    def run(*args, **kwargs):
        if args[:3] == ("kind", "get", "clusters"):
            return k8s.CLUSTER
        if args[:3] == ("kind", "get", "nodes"):
            return "test-node"
        if args[:2] == ("docker", "inspect"):
            return json.dumps(
                [{"HostConfig": {"PortBindings": {"30080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(k8s.PORT)}]}}}]
            )
        if args[:3] == ("kind", "load", "docker-image"):
            if args[3] == "sandbox:built":
                sandbox_finished.set()
                if failure == "sandbox-load":
                    raise RuntimeError(failure)
            loaded.append(args[3])
        return ""

    def prepare_image(component, destination):
        if component == "sandbox":
            sandbox_started.set()
            assert deployed.wait(5), "Service deployment waited for its unrelated sandbox image"
            if failure == "sandbox-build":
                sandbox_finished.set()
                raise RuntimeError(failure)
        else:
            assert sandbox_started.wait(5), "Image builds were serialized"
        return f"{component}:built"

    def deploy(*args, **kwargs):
        assert loaded == ["a13n-service:built"]
        assert not (tmp_path / "deployment.json").exists()
        deployed.set()
        if failure == "deploy":
            raise RuntimeError(failure)

    monkeypatch.setattr(k8s.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(k8s, "run", run)
    monkeypatch.setattr(k8s, "prepare", lambda state: None)
    monkeypatch.setattr(k8s, "prepare_image", prepare_image)
    monkeypatch.setattr(k8s, "deploy", deploy)
    if failure:
        with pytest.raises(RuntimeError, match=failure):
            k8s.start(tmp_path, environments=True)
        assert not (tmp_path / "deployment.json").exists()
    else:
        k8s.start(tmp_path, environments=True)
        assert json.loads((tmp_path / "deployment.json").read_text()) == {
            "service_image": "a13n-service:built",
            "sandbox_image": "sandbox:built",
        }
    assert sandbox_finished.is_set(), "The launcher returned before joining its image worker"


def test_wrong_port_mapping_stops_before_mutation(tmp_path, monkeypatch):
    commands = []

    def run(*args, **kwargs):
        commands.append(args)
        if args[:3] == ("kind", "get", "clusters"):
            return "a13n-local\n"
        if args[:3] == ("kind", "get", "nodes"):
            return "a13n-local-control-plane\n"
        if args[:2] == ("docker", "inspect"):
            return json.dumps([{"HostConfig": {"PortBindings": {}}}])
        return ""

    monkeypatch.setattr(k8s, "run", run)
    monkeypatch.setattr(k8s.shutil, "which", lambda name: "/bin/" + name)
    with pytest.raises(ValueError, match="mapping"):
        k8s.start(tmp_path)
    assert all(c[0] in {"docker", "kind"} for c in commands)
    assert not any("create" in c or "delete" in c or "build" in c for c in commands)


@helm
def test_a_packaged_chart_deploys_its_service_release(tmp_path):
    """A source chart deploys the development image; a release packages the chart at its Service version."""

    def images(chart: str) -> set[str]:
        output = subprocess.run(["helm", "template", "a13n", chart], capture_output=True, text=True, check=True).stdout
        pods = [
            d["spec"]["template"]["spec"]
            for d in yaml.safe_load_all(output)
            if d and d["kind"] in {"Deployment", "Job"}
        ]
        return {c["image"] for pod in pods for c in pod["containers"] if c["name"] not in {"redis", "postgresql"}}

    assert images(str(CHART)) == {"ghcr.io/converge-ai-labs/a13n-service:dev"}
    version = "1.2.3-rc.1"
    subprocess.run(
        ["helm", "package", str(CHART), "--version", version, "--app-version", version, "--destination", str(tmp_path)],
        capture_output=True,
        check=True,
    )
    assert images(str(tmp_path / f"a13n-service-{version}.tgz")) == {f"ghcr.io/converge-ai-labs/a13n-service:{version}"}


MANAGED = (
    "--set",
    "monitoring.vmagent.enabled=true",
    "--set",
    "monitoring.vmagent.prometheusUrl=http://prometheus:9090",
)


@helm
def test_managed_collector_is_singleton_private_and_uses_protected_persistent_storage():
    documents = render(
        *EXTERNAL,
        *MANAGED,
        "--set",
        "roles.control.autoscaling.enabled=true",
        "--set",
        "monitoring.vmagent.remoteWriteBearerTokenSecret.name=write-token",
        "--set",
        "monitoring.vmagent.remoteWriteCASecret.name=write-ca",
    )
    deployment = next(
        d for d in documents if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-monitoring")
    )
    assert deployment["spec"]["replicas"] == 1
    assert deployment["spec"]["strategy"] == {"type": "Recreate"}
    labels = deployment["spec"]["template"]["metadata"]["labels"]
    for service in (d for d in documents if d["kind"] == "Service"):
        assert not all(labels.get(k) == v for k, v in service["spec"]["selector"].items())
    assert all(
        d["spec"]["scaleTargetRef"]["name"] != deployment["metadata"]["name"]
        for d in documents
        if d["kind"] == "HorizontalPodAutoscaler"
    )
    pod = deployment["spec"]["template"]["spec"]
    assert pod["securityContext"]["runAsUser"] == 10001
    writer, vmagent = pod["containers"]
    assert writer["args"][-1] == "control"
    env = {entry["name"]: entry.get("value") for entry in writer["env"]}
    assert json.loads(env["A13N_MONITORING__COLLECTORS"])["vmagent"]["writer"] is True
    assert env["A13N_SERVER__HOST"] == "127.0.0.1"
    assert env["A13N_DATABASE__AUTO_MIGRATE"] == "false"
    assert "-httpListenAddr=127.0.0.1:8429" in vmagent["args"]
    assert "-remoteWrite.url=http://prometheus:9090/api/v1/write" in vmagent["args"]
    assert "-remoteWrite.bearerTokenFile=/etc/vmagent/token/token" in vmagent["args"]
    assert "envFrom" not in vmagent
    mounts = {entry["mountPath"]: entry for entry in vmagent["volumeMounts"]}
    assert mounts["/var/lib/a13n-monitoring/fragments"]["readOnly"]
    assert mounts["/var/lib/a13n-monitoring/fragments"]["subPath"] == "fragments"
    assert not mounts["/var/lib/a13n-monitoring/queue"].get("readOnly")
    volumes = {entry["name"]: entry for entry in pod["volumes"]}
    assert "persistentVolumeClaim" in volumes["monitoring"]
    assert volumes["remote-write-token"]["secret"]["secretName"] == "write-token"
    assert all(mount["name"] != "remote-write-token" for mount in writer["volumeMounts"])
    for d in documents:
        if d["kind"] == "Deployment" and d is not deployment:
            env = {entry["name"]: entry.get("value") for entry in d["spec"]["template"]["spec"]["containers"][0]["env"]}
            assert json.loads(env["A13N_MONITORING__COLLECTORS"])["vmagent"]["writer"] is False


@helm
def test_managed_preset_and_writer_environment_load_as_actual_settings(tmp_path, monkeypatch):
    settings_module = pytest.importorskip("a13n_service.settings")
    documents = render(
        *EXTERNAL,
        *MANAGED,
        "--set",
        "monitoring.deploymentPreset.enabled=true",
        "--set",
        "monitoring.deploymentPreset.workspaceIds[0]=ws_allowed",
        "--set",
        "monitoring.deploymentPreset.queryEndpoint=https://query.example.com",
        "--set",
        "monitoring.deploymentPreset.queryBearerTokenSecret.name=query-token",
    )
    config = next(d for d in documents if d["kind"] == "ConfigMap" and "service.toml" in d["data"])["data"][
        "service.toml"
    ]
    path = tmp_path / "service.toml"
    path.write_text(config)
    for d in (d for d in documents if d["kind"] == "Deployment"):
        with monkeypatch.context() as patch:
            for name in [name for name in os.environ if name.startswith("A13N_")]:
                patch.delenv(name)
            env = d["spec"]["template"]["spec"]["containers"][0]["env"]
            for entry in env:
                patch.setenv(entry["name"], entry.get("value", "test-token"))
            settings = settings_module.load_settings(path)
            role = d["metadata"]["name"].rsplit("-", 1)[-1]
            assert settings.monitoring.collectors["vmagent"].writer == (role == "monitoring")
            assert settings.monitoring.collectors["vmagent"].allow_http_reload
            assert settings.providers.require_https
            assert settings.providers.http_origins == ()
            if role == "control":
                assert settings.monitoring.deployment_preset.query_endpoint == "https://query.example.com"
                assert settings.monitoring.deployment_preset.workspace_ids == ["ws_allowed"]
                assert settings.monitoring.deployment_query_bearer_token.get_secret_value() == "test-token"
            else:
                assert settings.monitoring.deployment_preset is None


@helm
@pytest.mark.parametrize(
    "arguments",
    [
        ("--set", "monitoring.vmagent.enabled=true"),
        (*MANAGED, "--set", "monitoring.vmagent.remoteWriteUrl=http://user:password@metrics/write"),
        (*MANAGED, "--set", "monitoring.vmagent.remoteWriteUrl=http://metrics/write?token=secret"),
        ("--set", "monitoring.deploymentPreset.enabled=true"),
    ],
)
def test_managed_collector_rejects_missing_endpoints_and_url_credentials(arguments):
    with pytest.raises(subprocess.CalledProcessError):
        render(*EXTERNAL, *arguments)


@helm
def test_managed_collector_bootstrap_clears_stale_targets_but_preserves_queue(tmp_path):
    documents = render(*EXTERNAL, *MANAGED)
    pod = next(d for d in documents if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-monitoring"))[
        "spec"
    ]["template"]["spec"]
    script = next(c for c in pod["initContainers"] if c["name"] == "prepare-collector")["args"][0]
    script = script.replace("/var/lib/a13n-monitoring", str(tmp_path))
    import sys

    subprocess.run([sys.executable, "-c", script], check=True)
    fragment = tmp_path / "fragments/a13n-managed.yml"
    lock = tmp_path / "fragments/.a13n-vmagent.lock"
    inode = lock.stat().st_ino
    fragment.write_text("stale targets")
    queue = tmp_path / "queue/pending"
    queue.write_text("pending samples")
    subprocess.run([sys.executable, "-c", script], check=True)
    assert fragment.read_text() == "[]\n"
    assert stat.S_IMODE(fragment.stat().st_mode) == 0o600
    assert stat.S_IMODE(fragment.parent.stat().st_mode) == 0o700
    assert lock.stat().st_ino == inode
    assert queue.read_text() == "pending samples"


@helm
def test_environment_smoke_overlay_preserves_https_policy_except_the_fixture():
    arguments = (*LOCAL, "-f", str(k8s.ROOT / "deploy/kubernetes/helm/values-environments-smoke.yaml"))
    documents = render(*arguments)
    config = tomllib.loads(next(d for d in documents if d["kind"] == "ConfigMap")["data"]["service.toml"])
    assert config["providers"]["http_origins"] == ["http://a13n-scripted-model:8000"]
    assert "require_https" not in config["providers"]
    assert config["environments"]["kubernetes_clusters"]["in-cluster"]["allow_plaintext_envd"] is True


def test_isolated_launcher_target_uses_its_own_context_port_and_credentials(monkeypatch):
    import sys

    monkeypatch.setenv("K8S_CLUSTER", "isolated-check")
    monkeypatch.setenv("K8S_PORT", "18081")
    monkeypatch.delenv("K8S_STATE_DIR", raising=False)
    output = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "from scripts import k8s_local as k; import json; "
            "print(json.dumps([k.CLUSTER,k.CONTEXT,k.CONSOLE_URL,str(k.state_directory())]))",
        ],
        cwd=k8s.ROOT,
        text=True,
    )
    cluster, context, url, state = json.loads(output)
    assert (cluster, context, url) == ("isolated-check", "kind-isolated-check", "http://127.0.0.1:18081")
    assert state.endswith("a13n-service-kind-isolated-check")


def test_checkout_binary_is_selected_only_for_sandbox_build(monkeypatch):
    commands = []
    monkeypatch.setenv("K8S_SANDBOX_BINARY_SOURCE", "prebuilt")
    monkeypatch.delenv("K8S_BUILD_CACHE", raising=False)
    monkeypatch.delenv("K8S_SERVICE_IMAGE", raising=False)
    monkeypatch.delenv("K8S_SANDBOX_IMAGE", raising=False)
    monkeypatch.setattr(k8s, "run", lambda *args, **kwargs: commands.append(args) or "")
    for component in ("a13n-service", "sandbox"):
        k8s.prepare_image(component, component + ":ci")
    service, sandbox = commands
    assert "--build-arg" not in service
    assert sandbox[sandbox.index("--build-arg") + 1] == "ENVD_BINARY_SOURCE=prebuilt"


@helm
def test_kubernetes_browser_chart_is_independent_and_private():
    resources = render(
        *LOCAL,
        "--namespace",
        "service",
        "--kube-version",
        "1.34.0",
        "--set",
        "kubernetesBrowsers.enabled=true,kubernetesBrowsers.namespace=browsers",
    )
    objects = {(item["kind"], item["metadata"]["name"]): item for item in resources}
    config = tomllib.loads(objects["ConfigMap", "a13n-a13n-config"]["data"]["service.toml"])
    assert "environments" not in config
    profile = config["browsers"]["kubernetes_clusters"]["in-cluster"]
    assert profile["namespaces"] == ["browsers"]
    assert profile["image"] == "ghcr.io/converge-ai-labs/a13n-browser:dev"
    name = "a13n-a13n-browsers"
    assert objects["Role", name]["metadata"]["namespace"] == "browsers"
    binding = objects["RoleBinding", name]
    assert binding["subjects"][0]["namespace"] == "service"
    assert objects["Service", name]["spec"]["clusterIP"] == "None"
    policy = objects["NetworkPolicy", name]["spec"]
    assert policy["podSelector"]["matchLabels"]["browsers.a13n.dev/owner"] == profile["ownership_id"]
    assert [entry["ports"][0]["port"] for entry in policy["ingress"]] == [9222, 6081]
    for kind, component in [("Deployment", "control"), ("Deployment", "worker"), ("Job", "migrate-1")]:
        spec = objects[kind, "a13n-a13n-" + component]["spec"]["template"]["spec"]
        assert spec["automountServiceAccountToken"] is False
        assert any(volume["name"] == "kubernetes-api" for volume in spec["volumes"]) == (kind == "Deployment")


@helm
def test_kubernetes_browser_chart_requires_supported_kubernetes_only_when_enabled():
    assert not any(
        item["metadata"]["name"].endswith("-browsers") for item in render(*LOCAL, "--kube-version", "1.31.0")
    )
    with pytest.raises(subprocess.CalledProcessError) as refused:
        render(*LOCAL, "--kube-version", "1.31.0", "--set", "kubernetesBrowsers.enabled=true")
    assert "kubernetesBrowsers requires Kubernetes 1.32 or newer" in refused.value.stderr

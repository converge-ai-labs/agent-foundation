"""Service-managed upgrade against two local official sandbox images and a disposable Docker target."""

import asyncio
import os
from datetime import timedelta

import pytest
from a13n_service.infra.db import transaction
from a13n_service.providers.environment import envd_policy, envd_upgrade
from a13n_service.providers.environments.docker.management import DockerManagement
from a13n_service.runs.environments import execution, lifecycle
from a13n_service.runs.environments.bindings import SessionHead
from a13n_service.runs.environments.schemas import Handle
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadSessionBindingRow

from ..environments_support import backdate, reserve
from ..test_environment_envd_upgrade import inspect_first_use

OLD = os.environ.get("A13N_TEST_DOCKER_ENVD_OLD_IMAGE")
NEW = os.environ.get("A13N_TEST_DOCKER_ENVD_NEW_IMAGE")
pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(not OLD or not NEW, reason="Requires two local official Docker Envd images"),
]


@pytest.mark.parametrize("case", ["upgrade", "no_restart", "unavailable", "missing", "waiting"])
async def test_managed_restart_retires_only_verified_docker_session_owners(
    service, scripted_model, runs_kit, monkeypatch, case
):
    import docker

    await runs_kit.pause_sweeps(service)
    assert OLD is not None and NEW is not None
    old_version, new_version = OLD.rsplit(":", 1)[1], NEW.rsplit(":", 1)[1]
    monkeypatch.setattr(envd_policy, "VERSION", old_version)
    provider = await service.client.post(
        f"{service.api}/environment-providers",
        json={"type": "docker", "name": "Local upgrade", "config": {"envd_http": {"host": "127.0.0.1"}}},
    )
    assert provider.status_code == 201, provider.text
    template = await service.client.post(
        f"{service.api}/environment-templates",
        json={
            "name": "Local Envd upgrade",
            "provider_id": provider.json()["id"],
            "config": {"recipe": {"image": OLD, "execution": "envd_http", "pull_policy": "never"}},
        },
    )
    assert template.status_code == 201, template.text
    instance = await reserve(service, template.json()["id"])
    environment_id = instance["id"]
    engine = await asyncio.to_thread(docker.from_env)
    container_name = "a13n-" + environment_id

    async def handle():
        async with transaction(service.runtime.storage) as db:
            instance = await db.get_one(EnvironmentRow, environment_id)
            assert not instance.failure, instance.failure
            return instance.status, Handle.model_validate(instance.handle) if instance.handle is not None else None

    async def session_record(thread_id):
        async with transaction(service.runtime.storage) as db:
            binding = await db.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            return SessionHead.model_validate(binding.head).session

    try:
        async with asyncio.timeout(30):
            while (await handle())[0] != "ready":
                await lifecycle.advance(service.runtime, environment_id, owner="docker-create")
                state, stored = await handle()
                if state == "creating":
                    await backdate(service, environment_id, next_operation_at=timedelta(seconds=1))
                    await asyncio.sleep(0.1)
        assert stored is not None and stored.envd_version == old_version
        container = await asyncio.to_thread(engine.containers.get, container_name)
        agent = await runs_kit.create_agent(service, scripted_model, user_questions=case == "waiting")
        mounts = [{"name": "workspace", "environment_id": environment_id}]
        scripted_model.call("shell_exec", {"command": "echo first >> proof.txt"}, call_id="call-first")
        if case == "waiting":
            scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call-question")
        else:
            scripted_model.say("First work complete")
        first = await runs_kit.start_thread(service, agent, "Use the old daemon", environments=mounts)
        thread_id = first["thread"]["id"]
        await (await runs_kit.attempt(service))
        run = await runs_kit.get_run(service, first["run"]["id"])
        assert run["status"] == ("waiting" if case == "waiting" else "completed"), run
        old = await session_record(thread_id)
        assert old is not None and old.status == "active"

        if case == "upgrade":
            # The real managed guest job runs the native supervisor restart; only the artifact acquisition
            # is substituted. Both release binaries are already local, so the test needs no installer network.
            image = await asyncio.to_thread(engine.images.get, NEW)
            donor = await asyncio.to_thread(engine.containers.create, image.id)
            try:
                binary = await asyncio.to_thread(lambda: b"".join(donor.get_archive("/usr/local/bin/a13n-envd")[0]))
            finally:
                await asyncio.to_thread(donor.remove)
            assert await asyncio.to_thread(container.put_archive, "/tmp", binary)
            monkeypatch.setattr(
                envd_upgrade, "installation_command", lambda **_: "mv /tmp/a13n-envd /usr/local/bin/a13n-envd"
            )
        elif case == "no_restart":
            script = envd_upgrade.script
            monkeypatch.setattr(envd_upgrade, "script", lambda _, **kwargs: script(old_version, **kwargs))
        elif case == "unavailable":

            async def unavailable(self):
                return None

            monkeypatch.setattr(DockerManagement, "managed_envd_owner", unavailable)
        if case == "missing":
            await asyncio.to_thread(container.remove, force=True)
        monkeypatch.setattr(envd_policy, "VERSION", new_version)
        scripted_model.call("shell_exec", {"command": "echo second >> proof.txt"}, call_id="call-second")
        scripted_model.say("Second work complete")
        if case == "waiting":
            second = await runs_kit.start_thread(service, agent, "Use the shared daemon", environments=mounts)
        else:
            response = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Continue working"))
            assert response.status_code == 201, response.text
            second = response.json()
        if case == "missing":
            _, operation = await execution._inspect(service.runtime, *await inspect_first_use(service, second))
            assert operation is not None
            await lifecycle.dispatch(service.runtime, operation)
            async with transaction(service.runtime.storage) as db:
                instance = await db.get_one(EnvironmentRow, environment_id)
                assert lifecycle.confirmed_loss(instance)
            return
        await (await runs_kit.attempt(service))
        run = await runs_kit.get_run(service, second["run"]["id"])
        assert run["status"] == "completed", run
        assert any(mount["environment_id"] == environment_id for mount in run["environment_mounts"]), run
        result = await asyncio.to_thread(container.exec_run, ["cat", "/workspace/proof.txt"])
        assert result.exit_code == 0 and result.output == b"first\nsecond\n"
        status, updated = await handle()
        assert status == "ready" and updated is not None
        assert updated.envd_version == (new_version if case in {"upgrade", "no_restart"} else old_version)
        current = await session_record(thread_id)
        assert current is not None and current.status == "active"
        assert (current.descriptor.generation != old.descriptor.generation) == (case == "upgrade")
        assert (current.descriptor.session_id != old.descriptor.session_id) == (case == "upgrade")
    finally:
        try:
            container = await asyncio.to_thread(engine.containers.get, container_name)
        except docker.errors.NotFound:
            pass
        else:
            await asyncio.to_thread(container.remove, force=True)
        await asyncio.to_thread(engine.close)

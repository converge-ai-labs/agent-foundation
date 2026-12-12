---
title: Browsers
description: Attach managed cloud or containerized Chromium browsers to Service agents, stream live browser views in Console, and support human takeover for logins.
---

Give an agent a `browser` when a task needs website navigation, JavaScript rendering, form filling, screenshots, or human login takeover. Browsers are managed independently of [environments](environments.md).

## Choose a browser backend

| Option                                                           | Stop/start keeping profile | Console live viewer & takeover | File upload/download  |
| ---------------------------------------------------------------- | -------------------------- | ------------------------------ | --------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)         | Yes (PVC retained on stop) | Yes                            | No                    |
| **Docker** / **Native** (Linux Service host)                     | Yes                        | Yes                            | Yes (`browser_files`) |
| **Cloud** (`browserbase`, `kernel`, `browser_use`, `cloudflare`) | No (ephemeral session)     | No                             | No                    |
| **External CDP** (`ws://` or `wss://` browser debugger endpoint) | Managed externally         | No                             | No                    |

## Quick start in Console

1. On the agent revision, enable the `browser` toolset and set its [tool permissions](agent-configuration.md#tool-permissions).
2. Add a provider under **Providers → Browser providers** (for cloud, Docker, Kubernetes, or Native), then create a browser under **Browsers**—or attach an External CDP URL directly under **Browsers**.
3. Open the thread's **Browser** panel, select the browser, choose tab scope (`thread` for this thread's tabs, `global` for existing/shared tabs), and save.
4. For Kubernetes, Docker, or Native browsers, click **Take control** anytime to log in or solve steps manually in the live viewer, then click **Return control** (**Hand back to agent**).

When the viewer supports resizing, take control and open **Display** to match the panel, set a desktop resolution, or adjust the selected page’s CSS viewport. Viewer zoom is local. If the preset exceeds Chromium’s native limits, the viewer shows the size it actually reached. Retained Docker Browsers created from older images keep a fixed desktop.

## Configure self-hosted and cloud providers

### Kubernetes

[Enable Kubernetes Browsers in Helm](configuration.md#kubernetes-browsers), then create a Kubernetes Browser provider in Console (`cluster: "in-cluster"`, using the namespace printed by Helm). Keep CDP and VNC private inside the cluster and restrict egress via `NetworkPolicy`. Set `width` and `height` in the Browser recipe to choose its initial desktop size.

### Docker and Native

Configure `service.toml` on a Linux host where `control` and `worker` share the browser root and Docker Engine (use host networking if Service runs in a container):

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

Create a provider via `POST /api/v1/browser-providers` (`type: "docker"`, `browserbase`, `kernel`, `browser_use`, or `cloudflare` with its `config` and `credential.api_key`).

## Reserve, attach, and bind via API

1. **Create a managed browser:** `POST /api/v1/browsers` with `{"provider_id": "...", "name": "Ops browser", "recipe": {}}` (or attach an existing browser-level `ws(s)://` debugger via `POST /api/v1/browsers/attach` with `{"name": "...", "cdp_url": "...", "headers": {}}`).
2. **Bind to a thread:** For a new thread, pass an ordered `browser_bindings` array on `POST /api/v1/threads`. For an existing thread, read `GET /api/v1/threads/{thread_id}/browsers`, then send `PUT` to the same path with the returned `ETag` in `If-Match`. The first item is the default. Replace `items` with `[]` to clear the bindings.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

External CDP attaches one stable live browser instance. The endpoint URL and headers are secrets; supply the complete browser-level WebSocket URL, including its path and query, through the attachment API. A reusable URL does not prove that the same instance is still running: for example, [Cloudbrowser connection documentation](https://cloudbrowser.tv/docs/connections) describes reconnecting to the same URL after pause and resume, but a resumed browser can expose new CDP target IDs. If the external owner replaces the instance, register a new Browser identity and explicitly rebind it; do not restore tab selection by matching URLs or titles. Releasing an external attachment removes Service access without stopping the external browser.

- **Lifecycle (`If-Match` required):** `POST /api/v1/browsers/{id}/prepare`, `/stop` (pauses self-hosted runtime while keeping profile), and `/release` (destroys managed browser/profile or forgets external CDP). Set `stop_after_seconds` / `delete_after_seconds` (self-hosted) or `idle_seconds` (cloud, default `1800`).
- **Programmatic takeover:** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback` (lease bounds configured under `[control] browser_control_*` in `service.toml`).

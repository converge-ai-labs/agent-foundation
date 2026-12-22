---
title: Host and Device browsers
description: Choose a browser for each WebUI conversation, set up Chromium on the Host or a paired Envd Device, take over a login, and annotate screenshots.
---

Choose where the Agent browses in **Chat options → Environments**. Use the **Host Browser** to watch the browser in WebUI. Use a [Device browser](#device-browser) to work with tabs or a separate profile on another computer.

## Browse on the Host

The local Host browser runs on the Linux or macOS computer serving [WebUI](webui.md#start-the-server). You can view it from another computer or phone. Linux shows a shared private desktop; macOS shows the current conversation's browser window.

### First-time setup

1. [Install the components](#install-host-components) on the Host. Start WebUI with computer sharing enabled and the default `browser.mode: auto`.
2. Open **Settings → Environments → Host browser**. Check the detected components and startup status. After fixing a missing component, choose **Retry browser startup**.
3. In the conversation's **Environments**, enable **Host Browser** and use **Full Control** for the local mode. If you selected more than one browser, choose the **Default browser**. Apply your changes.
4. Ask the Agent to open a page. Choose **View browser** if the viewer stays closed. To open a window yourself, choose **Browser → Open browser**.

The Agent gets Host browser tools when a Run starts with the browser ready. After startup or recovery, send a new message to use it.

### Install Host components

**Linux:** Install Chrome, Chromium, or Edge on the Host. For a container deployment, install the browser and display components in the image. On Debian or Ubuntu, add TigerVNC:

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends tigervnc-standalone-server
```

For window controls and display resizing, also install:

```bash
sudo apt-get install --no-install-recommends openbox x11-xserver-utils
```

Run as a non-root user to keep Chromium's sandbox. Running as root requires `--browser-no-sandbox` or `A13N_HARNESS_UI_BROWSER_NO_SANDBOX=1`, which disables that protection. WayVNC and Sway require a non-root account.

**macOS:** Install Chrome, Chromium, or Edge and run Harness UI as the logged-in desktop user. For window preview on macOS 14 or later, grant Screen Recording permission to the app running Harness UI. Keep the Mac unlocked and the window visible, then choose **Reconnect**. Automation works without preview.

### Detect and select executables

Harness UI looks for Chrome, Chromium, then Edge on the Host's `PATH` (Linux) or in `/Applications` and `~/Applications` (macOS). Linux uses the first complete display option below.

| Display  | Required components                                                   | Resizing                |
| -------- | --------------------------------------------------------------------- | ----------------------- |
| TigerVNC | `Xtigervnc` or `Xvnc`                                                 | With RandR and `xrandr` |
| x11vnc   | x11vnc and Xvfb                                                       | Fixed desktop           |
| WayVNC   | WayVNC with private sockets and input-disabled viewing, headless Sway | Dynamic desktop         |

In **Settings → Environments → Host browser**, choose **Scan** to check the current selections. Pick a detected executable, use **Other** for an absolute path, or choose **Automatic** to clear an override. Save and restart Harness UI after changing paths or startup mode. **Retry browser startup** uses the active configuration.

Conversations have separate windows but share logins, cookies, and preferences in `<data_root>/browsers/profile`. Protect the profile and backups as credentials. On Linux the browser uses basic password storage outside the OS keyring.

### Start and control the browser

Viewing starts read-only. Pause automation before entering credentials. During takeover, Host browser tools pause across conversations.

| Host  | To sign in                                                                                                                                | To resume                                                                                        |
| ----- | ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Linux | Choose **Take control**, click the remote desktop, and sign in. Other windows on the shared desktop are also visible.                     | Choose **Hand back to Agent**. After a disconnect, use **Reconnect control** to continue typing. |
| macOS | Choose **Pause automation** and sign in on the Mac. The preview includes the address bar but excludes separate popups and system dialogs. | Choose **Resume automation**. Closing the preview leaves automation paused.                      |

- **Clipboard:** During Linux takeover, allow clipboard access over HTTPS or localhost to sync plain text up to 65,536 characters. Unicode input needs extended clipboard support such as TigerVNC or WayVNC.
- **Layout checks:** During takeover, open **Display → Page viewport** to set a size in CSS pixels. Check the actual size reported by Chromium. Viewport changes preserve the page and login.
- **Recovery:** Closing the viewer keeps the browser running. After a connection loss, check the page before repeating an action. **Reset browser** replaces this conversation's window and can discard unsaved changes. If the shared runtime stops, choose **Try again**.

### Capture and annotate a screenshot

1. Choose **Capture and annotate screenshot** in the viewer. The editor freezes a local copy while the live browser continues.
2. Crop, draw, or add text. Use **Opaque redaction** to hide sensitive details. Undo with Ctrl/Cmd+Z.
3. Choose **Copy PNG** and paste into the composer. Check the attachment, add your request, and send. **Download PNG** saves a copy locally.

## Device browser

Use a paired computer's browser without mounting a directory or enabling Shell or desktop access. The Agent can operate tabs in the connected browser, including signed-in pages. Choose `managed` for a separate profile.

1. On the Device, [connect Envd](environments-and-projects.md#connect-and-approve-envd) with **Browser control** on. For an existing connection, restart the same command with `--browser auto`, or set `A13N_ENVD_BROWSER_MODE=auto` in its launch environment. Keep your original Host URL, instance and access options. For example:

   ```console
   a13n-envd connect https://work.example.com --browser auto
   ```

2. To use existing tabs, open `chrome://inspect/#remote-debugging` in Chrome on the Device (`edge://inspect/#remote-debugging` in Edge) and enable remote debugging. Select the matching **Browser channel** when pairing. Approve the prompt on the Device when the Agent first connects.

3. After restarting Envd, open **Chat options → Environments** in WebUI. Refresh the connection beside the Device, turn on its browser switch, and choose the **Default browser** if you enabled more than one. Select **Apply** for a new chat or **Save** for an existing one. You can also set these defaults in Project settings.

4. Send a new message and check **Device Browser** in the conversation header. This menu shows the active mode and offers **Retry** after a rejected prompt or disconnect. The browser window stays on the Device.

In `auto` mode, Envd looks for the browser's `DevToolsActivePort` file. If it finds no endpoint or listener, it starts a managed browser with a separate, persistent profile. That profile has its own sign-ins. Denying approval stops the attempt. Use `--browser attach` to require the existing browser or `--browser managed` to always use the separate profile.

HTTP Devices need a reverse WebSocket connection through **Connect device**. If WebUI reports **Host client update required**, update `a13n-envd-client` on the Harness UI Host and restart Harness UI. See [Envd browser options](../a13n-envd/configuration.md#connect-to-harness-ui) for channels, executable paths, and profiles.

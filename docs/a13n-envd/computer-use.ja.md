---
title: Computer Use（デスクトップ操作）
description: Envd を通じて Linux、macOS、Windows のデスクトップを操作します。スクリーンショットでの画面確認、ポインターとキーボードの入力、OS 標準のアクセシビリティツリーに対応します。
---

`a13n-envd` で `computer_use` を有効にすると、画像を扱えるエージェントがディスプレイを確認し、ポインターやキーボードの入力を送信できます。OS 標準のアクセシビリティツリーの調査や、クリップボードのテキストの読み書きもできます。

## プラットフォーム別の要件

| プラットフォーム | デスクトップの要件                                                                                            | 入力と補足                                                                                                               |
| ---------------- | ------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| macOS            | GUI セッションにログインし、\*\*画面収録（Screen Recording）**と**アクセシビリティ（Accessibility）\*\*を許可 | ポインター操作、キーの組み合わせ、`computer_type_text`、スクロール                                                       |
| Linux            | 認証済みの X11（`DISPLAY` と `XAUTHORITY`、RandR 1.5、XKB、XTEST が必要。Wayland は非対応）                   | ポインター操作、キーの組み合わせ、段階的なスクロール。テキストを入力するには、クリップボードに書き込んでから貼り付けます |
| Windows          | ユーザーがサインイン済みで、ロックされていない対話型デスクトップ                                              | ポインター操作、スキャンコードによるキーの組み合わせ、`computer_type_text`、段階的なスクロール                           |

Computer Use を利用するには、Envd の OS サンドボックスを無効にし（`sandbox.mode = "disabled"`）、エグレスに `inherit` を指定します。

## デスクトップに接続して紐づける

1. 操作対象の GUI セッション内でターミナルを開き、`--computer-use true` を指定して Envd をペアリングします。

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. WebUI の **Settings → Environments** で確認コードを承認し、OS が求めるデスクトップ操作の権限を付与します。Envd の待機時間は `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS` で指定します（デフォルトは 120 秒）。
3. **Full control** で Device を Project またはスレッドに紐づけます。画面の確認だけを許可する場合は、`permission_ceiling` に `environment.computer.describe`、`.observe`、`.zoom` などを明示します。

### アップグレード後に macOS の権限を復旧する

`a13n-envd` バイナリを置き換えると、設定のスイッチがオンのままでも、macOS の TCC で付与した権限が無効になることがあります。

1. Envd を停止し、**システム設定 → プライバシーとセキュリティ**の\*\*アクセシビリティ（Accessibility）**と**画面収録（Screen Recording）\*\*を開きます。
2. `a13n-envd` バイナリ（または起動用アプリ）をリストから削除して追加し直します。両方のスイッチをオンにして Envd を再起動します。

## 画面・入力・クリップボードのツール

| ツール                                                                | 用途                                                                                                                            |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `computer_describe` / `computer_observe`                              | ディスプレイを一覧表示し、スクリーンショットを取得します（`observation_id`、最大辺は 256～2048 px）                             |
| `computer_zoom`                                                       | `observation_id` を指定して一部の領域を高解像度で切り出します。クリックには引き続き画面全体を基準とした座標を使います           |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | 最新の `observation_id` に対応する画面座標でポインターを操作します                                                              |
| `computer_type_text`, `computer_press_keys`                           | Unicode テキストを入力する（macOS/Windows）か、`["meta", "v"]` のようなキーの組み合わせを押します                               |
| `computer_read_clipboard`, `computer_write_clipboard`                 | 最大 16 KiB の UTF-8 テキストをクリップボードから読み取るか、クリップボードに書き込みます（`environment.computer.*_clipboard`） |

## OS 標準のアクセシビリティ

Envd は macOS（AX）、Windows（UIA）、Linux の X11（`org.a11y.Bus` 経由の AT-SPI）で、範囲に上限を設けたセマンティックな UI ツリーと、それに対する操作を提供します。

- **読み取りツール:** `computer_accessibility_describe`、`_roots`、`_inspect`、`_find`、`_read`、`_range`、`_range_read`（`environment.computer.a11y_*` を許可します）。
- **変更ツール:** `computer_ax`、`computer_uia`、`computer_atspi`。これらが呼び出す OS 標準の操作（`environment.computer.ax_perform_action` や `uia_invoke` など）を、`permission_ceiling` で個別に許可する必要があります。

## Python EIP クライアントの使用例

```python
from a13n_envd_client.eip.v1 import ComputerRegion

async with session.observe_computer(max_dimension=1280) as reader:
    screenshot = b"".join([chunk async for chunk in reader])
    obs = reader.opened.observation

async with session.zoom_computer(
    observation_id=obs.observation_id,
    region=ComputerRegion(left=0, top=0, right=obs.width // 2, bottom=obs.height // 2),
) as reader:
    detail = b"".join([chunk async for chunk in reader])
```

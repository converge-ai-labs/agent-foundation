---
title: コマンドを実行してプロセスを観測する
sidebarTitle: コマンドとプロセス
description: シェルコマンドを単発で実行し、バックグラウンドプロセスの起動、出力を消費しないページ読み取り、標準入力の転送、シグナルによる制御を行う方法です。
---

フォアグラウンドで実行し、上限付きの出力を受け取る場合は `environment.operations.shell` を使います。複数の呼び出しにまたがってコマンドを観測・制御する場合は `environment.operations.processes` を使います。このページでは型付きのプロバイダー API を扱います。`shell_exec` や `shell_wait` などの Harness ツールには、それぞれ別のシグネチャがあります。

Direct Local でコマンドを実行する前に、実行ファイルを許可するか、シェルプロファイルを設定します。ファイル操作専用のクイックスタートではコマンドは無効です。コマンドはホストのユーザーアカウントで起動し、マップしたディレクトリを作業ルートとします。OS レベルのサンドボックスが必要な場合は Local Envd または Docker を使います。

## 設定済みの実行ファイルを起動する

Python 環境に `a13n-harness` をインストールした状態で、次の手順を実行します。

1. 以下のプログラムを `command_example.py` として保存します。
2. `python command_example.py` を実行します。
3. `hello from command` が表示され、正常に終了することを確認します。プログラムは終了コードと取得した標準出力の両方を検証します。

プログラムは解決済みの Python 実行ファイルを許可し、一時ディレクトリを `/` にマップして、一つの実行スコープを開きます。エージェント、ネットワーク、コンテナ、モデルのアカウントは不要で、ローカルで実行できます。

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

独自のプログラムでも、実行ファイルの許可、作業パスの選択、上限のある出力ポリシーの設定を行います。`ArgvCommand` はシェルで解析せず、引数のタプルをそのまま渡します。パイプなどのシェル構文を使うにはシェルプロファイルを設定し、その ID を `ShellCommand(profile_id=..., script=..., login=...)` に渡します。

## コマンドリクエストのフィールド

| フィールド        | 既定値・意味                                                                                      |
| ----------------- | ------------------------------------------------------------------------------------------------- |
| `command`         | 必須。`ArgvCommand` または `ShellCommand`                                                         |
| `cwd`             | この環境での論理的な作業パス。省略可能                                                            |
| `environment`     | `CommandEnvironment(set={}, unset=())`。変更内容はプロバイダーのポリシーに照らして検証される      |
| `network`         | `configured`。`deny` は通信の遮断を要求し、それを適用できないプロバイダーはコマンドを拒否する     |
| `limits`          | `CommandLimits()`。実経過時間、標準入力のバイト数、プロセス数、メモリ、CPU 時間を任意で制限できる |
| `initial_stdin`   | 起動時に渡す任意のバイト列                                                                        |
| `keep_stdin_open` | 既定は false。後から標準入力に書き込む場合は true                                                 |
| `output_policy`   | インライン出力と総出力の有限な上限、および超過時のポリシー。必須                                  |

後から入力を書き込む場合は、起動前に `keep_stdin_open=True` を設定します。指定できるのはプロバイダーが対応する制限だけです。非対応の制限は実行を送信する前に拒否されます。たとえば E2B はリクエストのタイムアウトとサンドボックスの TTL に対応しますが、コマンド単位の実経過時間の制限には対応していません。数値の制限には、該当する場合に有限の正の値を指定します。

リクエストの値は共通の上限内に収めます。環境変数のキーは空にできず、設定と解除を合わせて一意とし、NUL と `=` を含めないでください。値にも NUL は含められません。一つのリクエストで指定できる環境変数は最大 1,024 件です。コマンドの値は空でなく NUL を含まないものとし、最大 1,025 個、エンコード後で 1 MiB までです。プロバイダーのポリシーでさらに制限される場合があります。

## 起動、確認、待機、解放

長時間実行するコマンドでは、実行を開いて、任意のインターフェースである `processes` を取得します。

1. `start(request)` を一度呼び出し、返されたハンドルを保持します。
2. そのハンドルを使って出力を読み、状態を確認します。完了を観測する必要がある場合は、時間に上限を設けた `wait` を使います。
3. アプリケーションからコマンドを止める必要がある場合は、対応するシグナルか `kill` を明示的に使います。
4. 観測が不要になったら解放します。`release` は出力の観測を切り離しますが、バックグラウンドプロセスは実行を続けます。

実行の記述子に示されたアクションだけを選びます。

| メソッド                                             | 動作                                                                                                           |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | 実行にひも付くプロセスハンドルと受領情報を含む `ProcessStartResult` を返す                                     |
| `list(limit=...)`                                    | 対応する場合に上限付きでプロセスを検出する。出力の観測には接続しない                                           |
| `rebind(identity, output_policy=...)`                | 対応する場合に、対象となる保持済みのネイティブプロセスへ明示的に接続する                                       |
| `inspect(handle)`                                    | 現在の状態と、取得可能なメタデータを読み取る                                                                   |
| `wait(handle, condition=..., timeout_seconds=...)`   | `initial_terminal` または `tree_cleaned` を `timeout_seconds` まで待つ。タイムアウト後もプロセスは稼働を続ける |
| `read_output(handle, ..., policy=...)`               | カーソルまたはオフセットを明示して stdout と stderr を上限付きで観測する                                       |
| `write_stdin(handle, data, close_after_write=False)` | バイト列を書き込み、受け付けたバイト数と入力状態を返す                                                         |
| `close_stdin(handle)`                                | 出力を読み取らずに入力を閉じる                                                                                 |
| `signal(handle, "interrupt" or "terminate")`         | 対応済みのシグナルで協調的に制御する                                                                           |
| `kill(handle)`                                       | 強制制御のための独立した操作                                                                                   |
| `release(handle)`                                    | プロセスを稼働させたまま、出力の観測を切り離す                                                                 |

コマンドの終了、出力の完了、プロセスツリーの後処理は別々に確認します。`initial_terminal` が観測するのはコマンドの終了状態です。ツリーの後処理が残っている場合があります。取得できる場合は、フェーズ、終了理由、終了コードまたはシグナル、タイムスタンプ、後処理の結果を確認します。状態が `missing` または `unknown` の場合、再実行するか決める前にターゲット環境を確認してください。

プロバイダーが返したハンドルはそのまま使います。`ProcessIdentity` はプロバイダー、環境、世代、ネイティブプロセスを識別しますが、アクセスできるかは現在の実行で決まります。`list` と `rebind` は対応する場合にだけ使います。Harness の実行内でのみ有効なプロセス参照は、プロバイダー API に渡さないでください。

## 保持された出力を読み取る

起動前に `EnvironmentOutputPolicy` を指定します。`max_inline_bytes` と `max_output_bytes` は正の値とし、インラインの上限を総出力の上限以下にします。`overflow="fail"`、`"truncate"`、`"retain"` のいずれかを指定します。このポリシーは環境操作用です。`ToolOutputPolicy` では `spill` など別の超過時オプションを使います。

プロセス出力は上限付きのページに分けて読み取ります。

1. stdout と stderr に個別のカーソルまたは開始オフセットを指定し、ポリシーと一緒に `read_output()` に渡します。出力を待つ場合は `wait_seconds` を設定します。既定値は 0 です。
2. 返されたチャンクを `start_offset` の位置に配置し、そのストリームの次のカーソルを保持します。読み取りではバイト列を消費しないため、同じ範囲を再読できます。
3. ストリーム全体が保持されたかを判断するため、`read_output()` の `available_start`、`available_end`、取得の種類、取得範囲、出力元、破棄・生成されたバイト数、完了フラグを確認します。

保持出力の参照を読み取ったり解放したりするには、別の `outputs` インターフェースを使います。プロセスハンドル、出力参照、出力カーソルはそれぞれ異なるので、その値を発行した API に渡してください。通常の `shell.exec` は上限付きのインライン出力を返し、返る前に自身の保持リソースを解放します。

SDK 経由のテキスト観測では、生成された出力の総量が不明だったり、履歴に欠落があったりします。待機を繰り返しても、破棄されたバイト列の復元や観測上限のリセットはできません。上限を超える出力も完全に保持する必要がある場合は、保存ポリシーを明示したアプリケーションログに書き出します。接続が切れたり観測結果が見つからなかったりした場合は、再実行を決める前にコマンドの結果を確認してください。

## ポートとライフサイクル

サービスが待ち受けるまで待つには、実行が対応していれば任意の `ports` インターフェースを使います。一度だけ観測するには `inspect(PortTarget(...))`、期限を指定して待つには `wait(target, desired="listening" or "not_listening", timeout_seconds=...)` を呼び出します。`PortTarget` では 1〜65,535 のポートと、アドレスの選択を指定できます。既定値は `loopback` で、対応する場合は `any` も使えます。

Envd はポートの観測に対応します。Direct Local では `allowed_ports` が空でなければ、ファイル操作専用の実行でも利用できます。Direct Local が調べるのは `127.0.0.1` 上の許可リストにあるポートだけで、`address="any"` は拒否されます。ポートの観測によって、サービスの公開や公開トンネルの作成が行われることはありません。

使用後は各実行スコープを閉じます。クローズは実行が所有するリソースを解放しますが、背後のターゲットを停止・破棄しません。プロセスが残るかはバックエンドによります。[ライフサイクルの復旧](lifecycle.md)とコマンドの再実行は別々に扱ってください。

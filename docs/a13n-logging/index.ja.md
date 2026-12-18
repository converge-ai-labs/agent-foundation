---
title: ロギング
description: a13n-logging を使い、アプリケーションの起動時に構造化 JSON ログやコンソールログを設定し、処理をひも付けるコンテキストフィールドを追加します。
---

`a13n-logging` は、Python のログをターミナル、JSON ログの収集先、ローテーション付きの JSON ファイルに出力するためのパッケージです。出力先は実行プログラムで設定し、アプリケーション内では名前空間を付けたロガーを使います。

## ローカルでサンプルを動かす

1. Python 3.13 以降のアプリケーションで `uv add a13n-logging` を実行してインストールします。
2. 次のコードを `logging_example.py` として保存します。
3. `uv run python logging_example.py` を実行します。

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

標準出力に JSON レコードが 1 件出力されます。`message` は `job_started`、`job_id` は `job-example`、`attempt` は `1` です。UTC の `timestamp`、`level`、`logger` も含まれます。ターミナルで読みやすく表示するには、`LogFormat.pretty` に切り替えると Rich 形式で出力されます。

## 実行プログラムでログを設定する

実行プログラムで `configure_logging()` を一度呼び出し、`my_application` や `a13n_harness` など、対象の Python ロガーの名前空間を指定します。ライブラリのモジュールでは `get_logger(__name__)` を使い、ハンドラーの設定は実行プログラムに任せます。

| キーワード引数                | 既定値             | 用途                                                                                                   |
| ----------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------ |
| `level: str`                  | `"INFO"`           | 標準のログレベルを指定します。大文字・小文字は区別しません。無効なレベルを指定すると設定に失敗します。 |
| `log_format: LogFormat`       | `LogFormat.pretty` | 標準出力の形式を `pretty` または `json` の列挙値から選びます。                                         |
| `logger_names: Sequence[str]` | `()`               | 対象の名前空間を指定します。既定の空タプルではどの名前空間にも設定しません。                           |
| `stdout: bool`                | `True`             | レコードを標準出力に送ります。                                                                         |
| `file: LogFile \| None`       | `None`             | ローテーション付き JSON ファイルへの出力を追加します。標準出力の形式とは独立しています。               |

設定は `logging.config.dictConfig()` で直ちに反映されます。指定した名前空間にハンドラーと `propagate=False` が設定され、それ以外のロガーは有効なままです。

stdio を使う MCP などのプロトコル用に標準出力を空けておくには、ログをファイルだけに出力します。ログの設定前に、出力先の親ディレクトリを作成してください。

`LogFile` では、ローテーションするファイルのパス、バイト数の上限、バックアップの保持数を指定します。ファイルには常に JSON で記録し、標準出力の形式は `LogFormat` で別途指定できます。

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

次のレコードを追加すると `max_bytes` を超える場合は、現在のファイルを `.1` に移し、古いバックアップの番号を繰り下げます。`backups` は現在のファイルを除いたバックアップの数です。`max_bytes` と `backups` にはどちらも正の値を指定し、プロセスごとに別の出力パスを使ってください。標準出力とファイルは片方だけ、または両方を有効にできます。ほかの出力先を使う場合は、標準ライブラリのハンドラーを設定します。

## コンテキストのフィールドと例外

ジョブやリクエストを `log_context(**fields)` で囲むと、設定済みのハンドラーが処理するすべてのレコードに、対応する識別子が加わります。最初の例では、ブロックが `job_id` を、個別のログ呼び出しが `attempt` を追加します。

コンテキストをネストすると、同じ名前のフィールドは内側の値が優先されます。明示した `extra` と標準のレコード属性は、コンテキストのフィールドより優先されます。並行するタスクは別々のコンテキストを持ち、ブロック内で開始したタスクはそのブロックの値を引き継ぎます。独自のハンドラーでコンテキストのフィールドを使うには、`a13n_logging.context.ContextFilter` を追加してください。

`JsonFormatter` は、前述の標準フィールドと予約名以外の追加フィールドを、コンパクトな JSON として出力します。JSON に変換できない値には `str(value)` を使います。`PrettyFormatter` は Rich を使ってロガー名とメッセージ、キー順に並べた `key=value` 形式のフィールドを表示します。

### 記録する例外情報を選ぶ

例外のメッセージとトレースバックを記録するには、`logger.exception(...)` を使います。処理対象のデータを記録せずに、例外の種類やスタック上の位置から原因を調べるには、`exception_details(error)` を使います。

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

このレコードには `ValueError` という型とスタック上の位置が含まれ、文字列 `private execution payload` は含まれません。このヘルパーは例外の原因、コンテキスト、例外グループをたどり、親のインデックスと、取得できた整数のステータスコードや errno を記録します。上限は例外 32 件、各例外のフレーム 64 件です。メッセージ、ローカル変数、ソースコードの行、レスポンスボディは出力しません。ファイルパスと関数名は記録され、アプリケーション側で追加したフィールドはマスクされないため、記録する項目を選んでください。

独自のハンドラー向けに、このパッケージは上記の設定・コンテキスト用ヘルパーに加え、`JsonFormatter` と `PrettyFormatter` を公開しています。Harness のトレースとセマンティックイベントについては、[観測](../a13n-harness/observation.md)を参照してください。

## 動作を検証する

リポジトリをチェックアウトしている場合は、ルートからロギングのテストを実行できます。

```console
uv run --locked pytest packages/a13n-logging/tests
```

Logging は Harness や Service とは独立してリリースします。詳しくは、[パッケージの README](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md) と[リリースモデル](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md)を参照してください。

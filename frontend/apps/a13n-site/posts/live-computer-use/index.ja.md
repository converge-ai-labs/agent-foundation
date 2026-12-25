---
title: a13n の Live Computer Use：原子ツール、CodeAct、行単位の DSL
description: Live Computer Use から computer_batch を削除しました。原子ツールと CodeAct の組み合わせを、行単位の DSL と 3 つのリアルタイムモデル、計 72 セッションで比較しました。
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Agent Foundation（a13n）では、`a13n-envd` がデスクトップの画面取得と入力を、`a13n-harness` がストリームとツールの実行制御を担当します。ローカルでの対話は `a13n-harness-ui`、マネージド環境での実行は `a13n-service` が受け持ちます。[^live-arch]

Live Computer Use の提供を始めてから、リアルタイムのマルチモーダルモデルにデスクトップ操作をどう指示させるかを検討しました。当初の `computer_batch` は削除し、原子ツールと既存の CodeAct に統一しました。行単位のコマンド言語を別に用意する価値があるか、同じタスクで比べました。

## デスクトップ操作の仕組み

実行時の構成は 3 層です。

- **画面取得と入力（`a13n-envd`）。** `computer.open_screen_stream` はバイナリの `ESF1` フレームを送ります。エンコード前に 64×36 の格子上で画面をサンプリングし、変化がなければ送信を省き、静止状態が 5 秒続くと 1 枚送ります。送信側が保持する符号化済み画像は最大 1 枚で、読み取りが追いつかない間は古い送信タイミングを飛ばします。入力は `click`、`move`、`drag`、`scroll`、`type_text`、`press_keys` の 6 種類です。ほかに `zoom`、クリップボードの読み書き、OS のアクセシビリティツリー（macOS AX、Windows UIA、Linux AT-SPI）を使えます。
- **共有デスクトップの制御（`a13n-harness`）。** 人とモデルは同じ画面を操作します。`Guide` では観察と `overlay_set` によるホスト側の一時的な注釈だけを許可します。`Control` では変更操作ごとに検証時の `(share_epoch, control_epoch, mount_execution, geometry)` を固定し、送出直前に再確認します。ユーザーのマウス操作、対象の切り替え、`Esc` の 2 度押し、音声による割り込みで epoch が進むと、`LiveControlGate` は待機中の操作を取り消し、再実行しません。座標は `normalized_1000` の整数（0〜1000）で、`observation_id="live"` の場合は必要な時点で現在のフレーム寸法に対応付けます。
- **実行（原子ツールとインライン CodeAct）。** 単発の操作は直接呼び出します。連続操作、ループ、クリップボードの値に応じた分岐、ツリーを絞り込んでからのクリックには `CodeActCapability` の `run_code` を使います。

![画面は envd からモデルに届き、直接呼び出しも CodeAct からの入力も同じゲートを通る。](control-boundary.svg "図 1. Guide は観察と注釈を許可します。Control は入力を送るたびに権限を再確認し、中断した操作は再実行しません。")

Browser Use と同じ構成です。引数スキーマはネイティブのツール宣言に含め、複数の操作は制限付き Python で組み立てます。`CodeActConfig` の既定値 `catalog_argument_schemas=False` なら、指示文中のカタログは呼び出せる関数名だけで約 1 KB です。

## `computer_batch` を削除し、DSL を採用しなかった理由

クリックと入力のたびにモデルと往復せずに済むように、当初は 6 種類の操作をタグ付き共用体で表し、1〜8 ステップを `computer_batch` にまとめました。実際には 3 つの問題がありました。

- **スキーマと検証。** 全ステップ型で `kind` に既定値があり、Gemini Live の宣言では `required` から漏れました。モデルが省くと `union_tag_not_found` になります。[^pr-2547] ステップと座標で `extra="forbid"` を指定しないと、`mouse_button: "right"` が無視され、左クリックになりました。[^pr-2557] `enter`、`control`、`meta` などの小文字表記は `computer_press_keys` にしか記載がなく、バッチ内で `Return` や `Enter` と書いても修正方法が分かりませんでした。[^pr-2569]
- **実行経路の重複。** 修正後も `computer_batch` と `run_code` が併存し、9 ステップ以上の操作や読み取り結果に応じた分岐には CodeAct が必要でした。
- **保守範囲。** Harness UI のプロンプト、Service のツールカタログと保存済み設定にも同じ契約がありました。

[PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) で `computer_batch` と 6 つの `*Step` 型を削除しました。Service は信頼できる保存済み設定を読むときだけ過去の `computer.tools.batch` を無視し、新規の指定は未知のツールとして拒否します。

決まった手順には `commands: list[str]` のような行単位の DSL が向いているでしょうか。Skydive のプロトコル解析と、`freefall`、`MiniSkydive` などの実装を調べました。汎用 Python サンドボックスのない `freefall` は `act(lines)` で操作をまとめます。Harness にはすでにサンドボックスがあり、DSL を加えるとパーサー、別名の正規化、エラー案内を別途保守することになります。読み取りと分岐には依然として別の仕組みが要ります。そこで、モデルが `run_code` の Python よりも安定して DSL を書けるかを測りました。

## core12 の設計と 72 セッションの結果

オフラインで再生できる評価セットを別ブランチ [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench) の `dev/harness/live_computer_bench/` に置きました。

- **1280×720 の合成画面 4 枚。** ヘッドレス Chrome で PNG と各対象の DOM 上のピクセル境界を取得しました。16×16 のチェックボックスと似た再試行ボタンのある SaaS 一覧、ファイル名が 6 つ並ぶダークテーマの IDE、似たカードとスクロール領域のある 3 列のカンバン、半透明の承認フォームです。
- **`core12` は各レベル 3 問。**
  - **L1：** 似た名前のファイルを右クリック、350 ms のドラッグ、引用符・バックスラッシュ・改行・中国語を含む文字列の入力。
  - **L2：** 指定された 4 手と 8 手の操作、目標だけを示したカンバン操作。
  - **L3：** `Failed` の 5 行を選んで正しい再試行ボタンを押す操作、10 手のフォーム入力、複数項目の編集。
  - **L4：** クリップボードの内容による承認判断、アクセシビリティツリーを検索してクリック、`overlay_set` で 2 か所に注釈を付けてから入力。
- **送出時の採点。** 画面は固定し、実際に送られた操作の順序、半開区間で表したピクセル範囲、キー、入力文字列を照合します。モデルの返答は採点せず、ずれの距離、異なる引数名、余分な操作や順序違反を記録します。

どちらも PR #2570 を取り込んだ `a54dd07dc` で実行しました。

- **`atomic_codeact`** は本番と同じ原子ツールとインライン CodeAct（`catalog_argument_schemas=False`）で、`computer_batch` はありません。
- **`dsl_batch_v2`** は入力 6 種を `computer_batch(observation_id, commands: list[str])` に置き換えます。上限の 12 行を超えると全体を拒否します（`none ran`）。`type <literal>` は最初の空白以降をそのまま保持し、`click(x, y)`、`double X Y`、`right_click X Y`、`press ctrl+shift+p` やキーの別名も受け付けます。全件を検証し、同じ `LiveControlGate` を通して送出します。

初回成功は、最初のやり取りでツールエラーなく完了した場合です。複数回の呼び出しも含みます。最終成功はセッション全体の操作列で判定します。作業呼び出し数には CodeAct 内部の呼び出しを含めません。E2E は接続確立後からやり取りの終了までです。

モデルごとに各問題を各方式で 1 回ずつ、計 **72 セッション**を実行しました。再試行せず、開始時の `RealtimeError` 3 件も分母に含めました。

| モデル                  | 方式             | L1 / L2 / L3 / L4     | 初回成功率 | 最終成功数 | P50 E2E |
| ----------------------- | ---------------- | --------------------- | ---------: | ---------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |      83.3% |      10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |      83.3% |      11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |      58.3% |       7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |      33.3% |       8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |       8.3% |       1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |       0.0% |       1/12 |   9.21s |

キャッシュ分は入力に加算しません。出力の後の括弧は報告のあったセッション数、ダッシュは未報告です。

| モデル                  | 方式             | CodeAct 使用率 | 平均作業呼び出し数 | 観測入力（キャッシュ）/ 出力トークン |
| ----------------------- | ---------------- | -------------: | -----------------: | -----------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |            75% |               1.17 |          416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |             0% |               1.42 |          342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |            50% |               2.50 |           917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |             0% |               2.42 |           761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |            25% |               3.58 |    455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |             0% |               1.58 |            228,101 (154,047) / 7,653 |

![3 モデル、2 方式の最終成功数、初回成功率、遅延中央値、観測入力トークン数。](core12-results.svg "図 2. Gemini はどちらも DSL で最終成功が 1 問増えました。初回成功は Gemini 4 で同数、Gemini 3.8 で原子ツールと CodeAct が 3 問上回りました。")

- **最終成功数は近く、初回は原子ツールと CodeAct が上回りました。** 最終結果は `atomic_codeact` が 18/36（開始失敗を除くと 18/33、54.5%）、`dsl_batch_v2` が 20/36（55.6%）。両方成功が 16 組、両方失敗が 14 組、前者のみが 2 組、後者のみが 4 組です。初回は 18/36（50.0%）対 14/36（38.9%）。`dsl_validation` は 6 件で、うち 5 件が `gemini-3.8-live` でした。修正で差が縮まりました。原子ツール側で開始できた 33 件のうち `codeact_runtime` は 1 件でした。
- **`gemini-4-live` は使い分けが明確でした。** 開始できた L1 はすべて直接呼び出し、L2〜L4 はすべて `run_code` です。L2 と L3 はエラーも修正もなく 6/6、全体では開始できた 11 問中 10 問に成功しました。平均呼び出し数は 1.17 回、DSL は 1.42 回でした。
- **DSL はコンテキストと遅延を削減しました。** Gemini の宣言は 22.7 KB から 13.1 KB に縮小しました。観測入力の合計は Gemini 4 で 17.8%（報告数は 11 対 12）、Gemini 3.8 で 17.0% 減り、遅延中央値はそれぞれ 2.4 秒、3.9 秒短縮しました。この差なら CodeAct と並行して DSL を保守する必要はないと判断しました。

開始失敗 3 件（OpenAI 2 件、Gemini 4 が 1 件）はすべてツール数 20 の原子ツール側で、11 の DSL 側では 0 件でした。3 件では原因をツール数に求められません。接続時のタイムアウトと再接続は引き続き観測します。

## モデルとプロトコルに残る課題

1. **高解像度画面での位置特定。** `gpt-realtime-2.1` は両方式とも 1/12 で、成功は座標不要の `l1_extreme_literal` だけでした。`point_miss` は計 15 件。4 手の検索で最初のクリックはそれぞれ 116 px、58 px 外れました。位置特定にアクセシビリティ参照や別モデルを使うアプリもあります。
2. **ストリーミング入出力と制御。** 今回の Realtime / Live API はターン単位の `function_call` を使います。Skydive は WebRTC データチャネルで `computer.commands` を流し、各命令にフレームの取得時刻を付けます。`begin`、`delta`、`ready`、`cancel` により生成途中の表示と割り込み時の取り消しができます。
3. **計画と復旧。** 密集した操作対象、10 手の手順、ツールをまたぐ状態の復元はまだ難しい課題です。`gemini-3.8-live` は両方式で失敗行 5 件を選んで再試行した後にもう一度クリックし、ツリー検索では `find` を飛ばしてクリックしました。

この 3 点にはモデルの訓練とストリーミングプロトコルを一緒に設計する必要があります。現行の Live API では、原子ツールと既存の CodeAct を使う構成にしました。

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: ステップの識別子を必須にした変更：[PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547)。

[^pr-2557]: ステップと座標の厳密な検証：[PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552) に代わって [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) がマージされました。

[^pr-2569]: スキーマとバッチの案内でキー名を小文字に統一：[PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569)。

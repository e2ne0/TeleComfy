# インストールとホスト設定

[English](host.md) · [繁體中文](host.zh.md) · **日本語** · [README に戻る](../README.ja.md)

## インストールコマンドの内容

インストールコマンドは TeleChant のインストールだけを行います。キーボード入力や管理者権限は不要で、完了後に Bot が起動することもありません。

1. [uv](https://docs.astral.sh/uv/) がなければ、公式インストーラーでインストールします。
2. uv で Python 3.13 を用意します。パソコンにもともと入っている Python は使わず、変更もしません。
3. 最新のリリースをダウンロードし、必要なパッケージを入れて、起動できることを確認します。
4. `telechant` コマンドを作成します。必要に応じて、そのフォルダーを PATH に追加します。

先に内容を確認したい場合は、ダウンロードしてから実行します。

```sh
curl -LsSf https://telechant.com/install.sh -o install.sh
less install.sh
sh install.sh && export PATH="$HOME/.local/bin:$PATH"
```

```powershell
irm https://telechant.com/install.ps1 -OutFile install.ps1
notepad install.ps1
Get-Content -Raw install.ps1 | iex
```

スクリプトは `https://telechant.com/install.py` をダウンロードして実行します。内容はプロジェクト内の [releases.py](../app/setup/releases.py) と同じです。

| 場所 | 内容 |
|---|---|
| `~/TeleChant/versions/` | プログラム本体です。バージョンごとにフォルダーが分かれます |
| `~/TeleChant/data/`、`.env` | 設定と Bot トークン |
| `~/TeleChant/ComfyUI/` | TeleChant がインストールした ComfyUI |
| `~/TeleChant/tools/` | TeleChant 専用の Git。ダウンロードした場合だけ作成されます |
| `~/.local/bin/telechant` | 起動コマンド。Windows では `telechant.cmd` です |

`versions/` と `tools/` には自分のファイルを置かないでください。更新や再インストールのときに削除されることがあります。

Windows の `~` は `C:\Users\ユーザー名` です。別の場所に入れるには、インストール前に環境変数 `TELECHANT_HOME` を設定します。

ダウンロードが中断したり失敗したりした場合は、もう一度実行すると続きから再開します。`~/TeleChant` にすでに別の内容がある場合は、そのまま残してインストールを中止します。

## 更新

`telechant update` は、新しいバージョンをインストールし、起動できることを確認してから切り替えます。失敗した場合は元のバージョンを使い続けます。

- Bot の実行中も更新でき、再起動後に反映されます。
- 正式版があれば最新の正式版へ、なければ最新のベータ版へ更新します。古いバージョンに戻ることはありません。
- ひとつ前のバージョンを残し、それより古いものを削除します。変更のあるプログラムは残し、その場所を画面に表示します。
- 更新しても画像とモデルは変わりません。ベータ版の間はデータ形式が変わり、設定し直す必要がある場合があります。形式が変わるときは、先に設定を `~/TeleChant/backups/` にバックアップします。

## git clone でインストール

先に [uv](https://docs.astral.sh/uv/getting-started/installation/) と [Git](https://git-scm.com/downloads) をインストールします。

```sh
git clone https://github.com/TeleChant/telechant-bot.git
cd telechant-bot
uv run --locked --no-dev bot.py
```

設定、画像、モデルはこのフォルダーに保存されます。このドキュメントの `telechant` コマンドは、次のように読み替えてください。

| インストール版 | git clone |
|---|---|
| `telechant` | `uv run --locked --no-dev bot.py` |
| `telechant watch` | `uv run --locked --no-dev bot.py --watch` |
| `telechant setup` | `uv run --locked --no-dev bot.py --setup` |
| `telechant install` | `uv run --locked --no-dev bot.py --install` |
| `telechant report` | `uv run --locked --no-dev bot.py --report` |
| `telechant update` | `git pull` |

## 対応環境

| | 新しい ComfyUI を自動でインストール | 既存の ComfyUI を使用 |
|---|---|---|
| Mac（Apple Silicon） | 対応 | 対応 |
| Linux（AMD、NVIDIA） | テスト中 | 対応 |
| Windows（NVIDIA） | テスト中 | 対応 |
| Windows（AMD） | 非対応 | `COMFYUI_DIR` で公式の ROCm Portable を指定します |

- Python は uv が用意します。インストール版は Python 3.13、git clone 版は 3.10 以降に対応します。新しくインストールする ComfyUI は、別の Python 3.13 を使います。
- 新しい ComfyUI をインストールするには Git が必要です。Git がない場合、macOS と Windows では TeleChant 専用の Git をダウンロードするか確認します。システム設定は変わりません。Linux ではパッケージ管理ツールでインストールしてください。既存の ComfyUI を使う場合は Git は不要です。
- 既存の ComfyUI を使う場合、ComfyUI 公式は Python 3.12 から 3.14 を推奨しています。
- 既存の ComfyUI を使う場合、もとからある画像、モデル、ワークフローを削除したり上書きしたりすることはありません。追加されるのは次のものだけで、TeleChant を削除した後も ComfyUI に残ります。
  - 生成した画像と、画像の保存場所を識別する `TeleChant-Location.txt`。どちらも `output/TeleChant/` に入ります。
  - 所有者が同意してインストールしたモデル。
  - 所有者が画像のタグ付けのインストールに同意した場合は、`telechant_wd_tagger` ノード。必要なパッケージは ComfyUI の Python 環境に入ります。
- ソース、パッケージ、モデル、ノードは Desktop が管理します。Desktop の起動と終了は手動で行い、GPU は Desktop で選んでください。
- 前回のインストールが完了せず、フォルダー内に環境が残っている場合は、Python 3.10 から 3.14 に対応します。対応外のバージョンでは処理を中止し、削除が必要なフォルダーを表示します。
- Windows でキャラクターのアニメーションを見るには、[Windows Terminal](https://aka.ms/terminal) で開いてください。従来のコンソールではテキスト画面が表示されるので、案内に従って番号を入力し、トークンを貼り付けます。
- Windows で [WSL](https://learn.microsoft.com/windows/wsl/install) を使う場合は、WSL のターミナルを開き、macOS、Linux、WSL 用のインストールコマンドを実行します。インストールは Linux で確認済みですが、WSL 上ではまだ確認していません。WSL で GPU を使えるかどうかも未確認です。
- TeleChant と ComfyUI は同じ側にインストールしてください。WSL の TeleChant から、Windows にインストールした ComfyUI は使えません。WSL 内に別途インストールしてください。
- テキスト画面を使いたい場合は、`.env` に `TELECHANT_TEXT=1` を追加します。
- 「フォルダーを選ぶ」で選択画面を開けるのは macOS のみです。他の環境や SSH では、フォルダーのパスを貼り付けるかドラッグ＆ドロップしてください。

## モデルと追加機能のインストール

Telegram からインストールできるのは、そのグループの管理者でもある [Bot のオーナー](groups.ja.md#bot-のオーナー)だけです。

Desktop のモデルまたはカスタムノードのマネージャーで、対応するチェックポイント、必要に応じてアップスケーラーや対応する WDTagger と PreviewAny を準備し、`/start` を送って再確認してください。TeleChant は利用可能な項目に合わせてワークフローを準備します。基本の画像生成にはチェックポイントがあれば十分です。

| 項目 | 容量 |
|---|---|
| SDXL Base 1.0（既定のチェックポイント） | 約 6.94 GB。ホストに十分なメモリが必要です |
| Real-ESRGAN x4plus（任意のアップスケーラー） | 約 67 MB |
| WD Tagger v3（任意の画像タグ付け） | 約 1.26 GB |

セットアップでは、すでに利用できる互換項目をそのまま使います。対応するチェックポイントがない場合は、配布元から SDXL Base 1.0 をダウンロードします。選んだ任意の項目は、追加が必要なときに配布元からダウンロードします。

- グループを有効にしたあとも、オーナーはいつでも `/start` を送って追加機能をインストールできます。すべてインストール済みの場合、追加機能の選択画面は表示されません。
- ディスクの空き容量が不足している場合は、不足分を表示し、ダウンロードは始まりません。任意の項目をインストールできなかった場合でも、通常どおり画像を生成できます。

ホストで次のコマンドを実行することもできます。追加機能を入れる場合は、`--upscale` または `--tagger` を付けます。

```sh
telechant install
```

- 使えるグラフィックカードが 1 枚なら、そのカードを自動で使います。2 枚以上なら、Bot のオーナーがターミナルまたは Telegram で選べます。
- 選択を変える必要があるのは、使えるカードが 2 枚以上あるときです。Bot を停止してから `telechant setup` を実行するか、Telegram の **ComfyUI 起動プロファイル** で **グラフィックカード** を押します。操作できるのはオーナーだけです。次回の ComfyUI 起動時に反映されます。
- Windows の自動インストールが対応するグラフィックカードは NVIDIA のみです。AMD や Intel では、ご自身の ComfyUI を使ってください。
- 選択は Bot が ComfyUI を起動するときに適用されます。`COMFY_LAUNCH_ARGS` でデバイスを指定している場合は、その設定が優先されます。NVIDIA と AMD を切り替える場合は、ComfyUI を再インストールしてください。
- `--backend` で種類（`mac`、`nvidia`、`amd`、`cpu`）、`--gpu` でカードの ID を指定することもできます。CPU での画像生成は時間がかかります。

**ワークフローやモデルが壊れた場合**
- 既定のワークフロー `data/workflow.local.json` がない、読み込めない、または必要なノードが足りない場合は、オーナーが `/start` を送ると作り直せます。
- ワークフローのモデルが見つからないか壊れている場合は、同じメッセージからインストール済みのモデルを選ぶか、既定のモデルをダウンロードできます。
- 元のファイルは `data/workflow.old-1.local.json` のように番号付きで残ります。グループやトピックの設定、正常なワークフローはそのままです。

インストールの問題を報告するときは、`telechant report` を実行し、表示された要約を貼り付けてください。グラフィックカード、各手順にかかった時間、計測できたダウンロード量が表示されます。パス、ユーザー名、トークンは含まれません。

## ComfyUI の場所を指定する

初回セットアップや `telechant setup` で指定できます。手動インストール版や Portable を自分で設定する場合は、`~/TeleChant/.env` を編集します。

ComfyUI Desktop で起動し、端末で **起動中の ComfyUI** を選びます。旧バンドル版と Desktop の管理ビルドに対応します。TeleChant はそのインスタンスが報告する入出力フォルダーとモデル候補を使います。ポートまたは入出力フォルダーが変わった場合は、`telechant setup` で起動中の項目を選び直してください。

| 設定 | 説明 |
|---|---|
| `COMFYUI_DIR` | ComfyUI のフォルダーです。未設定の場合、新しい ComfyUI は `~/TeleChant/ComfyUI/` に入ります。[Windows Portable](https://docs.comfy.org/installation/comfyui_portable_windows) ではパッケージの最上位フォルダーか、その中の `ComfyUI` を指定できます |
| `COMFYUI_PORT` | ポートで、既定値は `8188` です。Desktop を選ぶと、実際に使用中のポートが保存されます |
| `COMFY_LAUNCH_ARGS` | ComfyUI を起動する際に渡すオプションです |

- 場所やポートを外部の環境変数で指定している場合は、その環境変数を変更してください。
- TeleChant は [Comfy CLI](https://docs.comfy.org/comfy-cli/reference) を使い、このパソコンの ComfyUI（`127.0.0.1`）に処理を送ります。すでに起動している ComfyUI はそのまま使えます。
- 起動時は、まず ComfyUI フォルダー内の `.venv` または `venv` を探し、次に有効になっている ComfyUI の環境を探します。Windows Portable では組み込み Python が対応する GPU を確認し、その Python で起動します。
- 画像の入力・出力フォルダーには、実行中の ComfyUI が返した場所を使い、終了後もその場所を引き継ぎます。初めて場所が返るまでは起動オプションから判断します。ComfyUI を手動で起動してフォルダーを指定する場合は、絶対パスを使ってください。

**起動プロファイル** — Telegram グループの作成者と管理者は、`/start` の「ComfyUI 起動プロファイル」で「自動」、Apple Silicon なら「Mac」、Linux や Windows なら「AMD」または「NVIDIA」を選べます。設定は全グループ共通で、手動起動と自動起動の両方に適用されます。「🔌 起動」を押せるのは登録済みの TeleChant Bot オーナーだけです。

**ComfyUI の停止** — 「⏻ 停止」ボタンとアイドル時の自動停止が対象とするのは、TeleChant が起動し、記録が残っている ComfyUI だけです。

## ターミナルなしで実行する

`~/TeleChant/.env` に `TELEGRAM_BOT_TOKEN` を記入します。[.env.example](../.env.example) を参考にするか、同名の環境変数を直接設定してください。

ターミナルで実行した場合、ログは自動で `data/bot.log` に書き込まれます。バックグラウンドで実行して出力をファイルに保存する場合も `data/bot.log` を使い、初回起動前に `data/` フォルダーを作成してください。

Telegram で言語を選んでいる場合は、その設定が優先されます。選んでいない場合は、ホストで選んだ言語を使います。

## 再起動とバックアップ

再起動するときは、まず実行中の Bot を通常の手順で停止し、終了を待ってから同じトークンで起動します。メッセージを処理したあと、Telegram に受信確認を返す前に Bot が異常終了すると、同じメッセージが再送される場合があります。

再起動後は待ち行列の処理を再開し、完成済みで未送信の画像も送ります。処理の記録は `data/jobs/` に保存され、完了すると削除されます。24 時間を過ぎると期限切れになります。

グループやトピックの設定、ワークフロー、Bot のオーナー情報など、TeleChant が作成するファイルは `~/TeleChant/data/` に保存されます。バックアップや別のパソコンへの移行では、Bot を停止してから `data/` と同じ階層の `.env` をコピーしてください。

- macOS と Linux では、このフォルダーを読み取れるのは自分のユーザーアカウントだけです。
- `data/` は Bot 専用です。自分のファイルを置くと、同名のファイルが上書きされる場合があります。

## 外付けドライブ

以下は macOS でのみ動作を確認しています。exFAT や FAT32 の外付けドライブには Python 環境と ComfyUI をインストールできないので、この 2 つは内蔵ディスクに置きます。

1. [git clone](#git-clone-でインストール) で TeleChant を外付けドライブにダウンロードします。
2. 起動するたびに、先に `export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/telechant"` を実行します。
3. `.env` の `COMFYUI_DIR` に内蔵ディスク上のパスを指定し、その親フォルダーを作成しておきます。
4. `uv run --locked --no-dev bot.py` を実行します。

これらのドライブではファイルのアクセス権を制限できず、同じパソコンの他のユーザーがトークンを読める場合があります。Bot は起動時に警告を表示します。

## アンインストール

先に Bot を停止し、残したいものをバックアップしてください。`~/TeleChant/` には設定、トークン、TeleChant がインストールした ComfyUI、モデル、画像が入っています。削除すると復元できません。インストール時に `TELECHANT_HOME` を設定した場合は、以下の `TeleChant` フォルダーをその場所に読み替えてください。

1. `~/TeleChant/` と起動コマンドを削除します。macOS と Linux では次のコマンドを実行します。

   ```sh
   rm -rf ~/TeleChant ~/.local/bin/telechant
   ```

   Windows（PowerShell）では次のコマンドを実行します。

   ```powershell
   Remove-Item -Recurse -Force "$HOME\TeleChant"
   Remove-Item "$HOME\.local\bin\telechant.cmd"
   Get-ChildItem "$HOME\.local\bin\.telechant-home-*" | ForEach-Object { $_.Delete() }
   ```

2. uv をもう使わない場合だけ削除します。他のプログラムが使っていることがあります。
   - macOS と Linux — `~/.local/bin/uv`、`~/.local/bin/uvx`、`~/.local/share/uv`、`~/.cache/uv`、`~/.config/uv` を削除します。
   - Windows — `~\.local\bin` にある `uv.exe`、`uvx.exe`、`uvw.exe` と、`%APPDATA%\uv`、`%LOCALAPPDATA%\uv` を削除します。
3. PATH を元に戻します。`~/.local/bin` に他のプログラムがない場合だけ、PATH から外してください。
   - macOS と Linux — `~/.zshenv`、`~/.bashrc`、`~/.bash_profile`、`~/.profile` のいずれかから、`# uv` とその直後の `export PATH=…` の行を削除します。
   - Windows — 「アカウントの環境変数の編集」で、`Path` から `…\.local\bin` を削除します。

Bot 自体は [BotFather](https://t.me/BotFather) で削除します。

## 開発

[git clone](#git-clone-でインストール) でソースコードを取得してから、次のコマンドを実行します。

```sh
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

コミット前に、`uv.lock` に固定されたバージョンの Black で Python ファイルを整形します。

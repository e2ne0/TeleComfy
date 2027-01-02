# 安裝與主機

[English](host.md) · **繁體中文** · [日本語](host.ja.md) · [回到首頁](../README.zh.md)

## 安裝指令做了什麼

安裝指令只負責安裝，不讀取鍵盤輸入、不要求權限，完成後也不會啟動 Bot。

1. 沒有 [uv](https://docs.astral.sh/uv/) 時，用官方安裝程式安裝。
2. 用 uv 準備 Python 3.13，不會使用或更動電腦原有的 Python。
3. 下載最新的發布版本，安裝所需套件，確認可以啟動。
4. 建立 `telechant` 指令。需要時把它所在的資料夾加入 PATH。

想先看內容，下載後再執行：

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

腳本會再下載 `https://telechant.com/install.py` 執行，內容和專案裡的 [releases.py](../app/setup/releases.py) 相同。

| 位置 | 內容 |
|---|---|
| `~/TeleChant/versions/` | 程式，每個版本一個資料夾 |
| `~/TeleChant/data/`、`.env` | 設定與 Bot token |
| `~/TeleChant/ComfyUI/` | 由 TeleChant 安裝的 ComfyUI |
| `~/TeleChant/tools/` | 只給 TeleChant 用的 Git，有下載時才會出現 |
| `~/.local/bin/telechant` | 啟動指令，Windows 是 `telechant.cmd` |

不要把自己的檔案放進 `versions/` 與 `tools/`，更新或重新安裝時可能會刪除。

Windows 的 `~` 是 `C:\Users\你的名稱`。安裝前設定環境變數 `TELECHANT_HOME` 可以改放在其他位置。

下載中斷或失敗時，再執行一次就會接續。`~/TeleChant` 已經有其他內容時，會停下來，不會更動它。

## 更新

`telechant update` 會先裝好新版並確認可以啟動，才切換過去。失敗時繼續使用原本的版本。

- Bot 執行中也能更新，重新啟動後生效。
- 有正式版時更新到最新的正式版，還沒有正式版時使用最新的 beta。不會換回較舊的版本。
- 保留前一個版本，更舊的會刪除。改過的程式不會刪除，畫面會說明位置。
- 更新不會動到圖片與模型。測試版（beta）期間資料格式可能改變，設定可能要重做。格式改變時，會先把設定備份到 `~/TeleChant/backups/`。

## 用 git clone 安裝

先安裝 [uv](https://docs.astral.sh/uv/getting-started/installation/) 與 [Git](https://git-scm.com/downloads)：

```sh
git clone https://github.com/TeleChant/telechant-bot.git
cd telechant-bot
uv run --locked --no-dev bot.py
```

設定、圖片與模型都放在這個資料夾。這份文件裡的 `telechant` 指令改成：

| 安裝版 | git clone |
|---|---|
| `telechant` | `uv run --locked --no-dev bot.py` |
| `telechant watch` | `uv run --locked --no-dev bot.py --watch` |
| `telechant setup` | `uv run --locked --no-dev bot.py --setup` |
| `telechant install` | `uv run --locked --no-dev bot.py --install` |
| `telechant report` | `uv run --locked --no-dev bot.py --report` |
| `telechant update` | `git pull` |

## 支援的環境

| | 自動安裝新的 ComfyUI | 沿用自己的 ComfyUI |
|---|---|---|
| Mac（Apple Silicon） | 可以 | 可以 |
| Linux（AMD、NVIDIA） | 測試中 | 可以 |
| Windows（NVIDIA） | 測試中 | 可以 |
| Windows（AMD） | 不行 | 用 `COMFYUI_DIR` 指定官方的 ROCm Portable |

- Python 由 uv 自動準備，不需要自己安裝。安裝版使用 Python 3.13，用 git clone 時支援 3.10 以上。新裝的 ComfyUI 另外使用 Python 3.13。
- 安裝新的 ComfyUI 需要 Git。電腦沒有時，macOS 與 Windows 會詢問是否下載一份只給 TeleChant 使用的 Git，不更改系統設定。Linux 請用套件管理工具安裝。沿用自己的 ComfyUI 時不需要 Git。
- 沿用自己的 ComfyUI 時，官方建議使用 Python 3.12 到 3.14。
- 沿用自己的 ComfyUI 時，不會刪除或覆寫你原有的圖片、模型與工作流，只會新增這些東西。移除 TeleChant 後，它們仍會留在 ComfyUI 裡：
  - 生成的圖片，以及辨認圖片位置用的 `TeleChant-Location.txt`，都放在 `output/TeleChant/`。
  - 主人同意後安裝的模型。
  - 主人同意安裝圖片轉標籤時，會加入 `telechant_wd_tagger` 節點，並在 ComfyUI 的 Python 環境安裝它需要的套件。
- 原始碼、套件、模型及節點由 Desktop 管理。請自行開啟及關閉 Desktop，並在 Desktop 裡選擇顯示卡。
- 上次安裝沒有完成、資料夾裡已有環境時，支援 Python 3.10 到 3.14。版本不合時會停下，並說明要移除哪個資料夾。
- Windows 請用 [Windows Terminal](https://aka.ms/terminal) 開啟，才會顯示角色動畫。舊的主控台視窗使用文字版畫面，請依提示輸入編號並貼上 token。
- 在 Windows 使用 [WSL](https://learn.microsoft.com/windows/wsl/install) 時，開啟 WSL 的終端機，執行 macOS、Linux、WSL 的安裝指令。目前只在 Linux 測試過安裝，還沒有在 WSL 裡測試，也沒有確認 WSL 能使用顯示卡。
- TeleChant 與 ComfyUI 要裝在同一邊。裝在 WSL 的 TeleChant 不能沿用裝在 Windows 的 ComfyUI，請在 WSL 裡另外安裝。
- 不想看動畫時，在 `.env` 加上 `TELECHANT_TEXT=1` 改用文字版畫面。
- 只有 macOS 可以用「選擇資料夾」開啟視窗。其他系統或透過 SSH 時，請貼上或拖放資料夾路徑。

## 安裝與補裝

只有 [Bot 主人](groups.zh.md#bot-主人)能從 Telegram 安裝，而且必須是該群組的管理員。

請在 Desktop 的模型或自訂節點管理器準備相容的檢查點，視需要加上放大模型或相容的 WDTagger 和 PreviewAny，再送出 `/start` 重新檢查。TeleChant 會使用現有選項準備自己的工作流程。基本圖片生成只需要檢查點。

| 項目 | 大小 |
|---|---|
| SDXL Base 1.0（預設檢查點） | 約 6.94 GB，主機要有足夠的記憶體 |
| Real-ESRGAN x4plus（選用的放大模型） | 約 67 MB |
| WD Tagger v3（選用的圖片標籤辨識） | 約 1.26 GB |

設定流程會沿用現有的相容項目。缺少相容的檢查點時，會從上游下載 SDXL Base 1.0。放大和圖片標籤功能在選用且需要補裝時，才會從上游下載對應項目。

- 群組啟用後，主人隨時可以再傳 `/start` 補裝。都已安裝時不會顯示選裝畫面。
- 磁碟空間不足時會列出還缺多少，而且不會開始下載。選用的項目沒有裝好時，仍可正常生圖。

也可以在主機執行，加上 `--upscale` 或 `--tagger` 補裝：

```sh
telechant install
```

- 只有一張顯示卡能用時會直接使用。兩張以上能用時，主人可以在終端機或 Telegram 選一張。
- 只有兩張以上能用時才需要更換選擇。先停止 Bot 再執行 `telechant setup`，或在 Telegram 的 **ComfyUI 啟動方案** 按 **顯示卡**。只有主人能操作，下次啟動 ComfyUI 時生效。
- Windows 自動安裝只支援 NVIDIA 顯示卡。AMD 與 Intel 要用自己的 ComfyUI。
- 選擇只在由 Bot 啟動 ComfyUI 時套用。如果已在 `COMFY_LAUNCH_ARGS` 指定裝置，就以該設定為準。NVIDIA 與 AMD 互換時要重新安裝 ComfyUI。
- 仍可用 `--backend` 指定種類（`mac`、`nvidia`、`amd` 或 `cpu`），或用 `--gpu` 指定顯示卡編號。CPU 生圖速度較慢。

**工作流或模型損壞**
- 預設工作流 `data/workflow.local.json` 不見、讀不出來，或缺少需要的節點時，主人傳 `/start` 就能重建。
- 工作流的模型不見或損壞時，可以在同一則訊息改選已安裝的模型，或下載預設模型。
- 原本的檔案會依編號保留，例如 `data/workflow.old-1.local.json`。群組與話題的設定不變，正常的工作流不會被改動。

安裝遇到問題要回報時，執行 `telechant report`，把印出的摘要貼上即可。摘要會列出顯示卡、每一步花了多久，以及量測到的下載量，不含路徑、使用者名稱與 token。

## 設定 ComfyUI 的位置

第一次設定或 `telechant setup` 會處理。手動安裝版或 Portable 要自行設定時，請修改 `~/TeleChant/.env`。

請開啟 ComfyUI Desktop，並在終端機選擇對應的**正在執行的 ComfyUI**。支援舊版內建的 ComfyUI 及新版 Desktop 管理的版本。TeleChant 使用該執行個體回報的輸入和輸出資料夾及模型選項。如果連接埠、輸入或輸出資料夾變更，請執行 `telechant setup` 重新確認執行中的項目。

| 設定 | 說明 |
|---|---|
| `COMFYUI_DIR` | ComfyUI 的資料夾。沒有設定時，新安裝會放在 `~/TeleChant/ComfyUI/`。[Windows Portable](https://docs.comfy.org/installation/comfyui_portable_windows) 可以填套件根目錄或內層的 `ComfyUI` |
| `COMFYUI_PORT` | 連接埠，預設 `8188`。選擇 Desktop 時會儲存實際使用的連接埠 |
| `COMFY_LAUNCH_ARGS` | 啟動 ComfyUI 時的參數 |

- 位置或連接埠由外部環境變數指定時，請從該處更改。
- TeleChant 使用 [Comfy CLI](https://docs.comfy.org/comfy-cli/reference) 將工作送到這台電腦的 ComfyUI（`127.0.0.1`）。已經啟動的 ComfyUI 可以直接使用。
- 啟動時先找 ComfyUI 資料夾裡的 `.venv` 或 `venv`，再找已啟用的 ComfyUI 環境。Windows Portable 會檢查內建 Python 支援的顯示卡，並用它啟動。
- 圖片的輸入與輸出資料夾，使用執行中 ComfyUI 回報的位置，關閉後沿用。手動安裝版或 Portable 第一次回報前依啟動參數判斷。手動啟動 ComfyUI 並指定這些資料夾時，請用絕對路徑。

**啟動方案**：Telegram 群組建立者與管理員可從 `/start` 的 **ComfyUI 啟動方案**選擇自動、Apple Silicon 的 Mac，或 Linux／Windows 的 AMD 或 NVIDIA。所有群組共用這項設定，手動啟動與自動啟動都會採用。只有已登記的 TeleChant Bot 主人可以按 **🔌 啟動**。

**關閉**：「停止」按鈕和閒置自動關閉，只會停止由 TeleChant 啟動且有紀錄的 ComfyUI。

## 沒有終端機的環境

先在 `~/TeleChant/.env` 填入 `TELEGRAM_BOT_TOKEN`，可以參考 [.env.example](../.env.example)，或直接設定同名的環境變數。

在終端機執行時，紀錄會自動寫入 `data/bot.log`。在背景執行、要把輸出寫成檔案時，也請用 `data/bot.log`，第一次啟動前先建立 `data/` 資料夾。

在 Telegram 選過語言時，優先使用那裡的選擇，否則沿用主機選的語言。

## 重新啟動與備份

重新啟動時，先正常停止目前的 Bot，等它結束後再用同一個 token 啟動。Bot 處理完訊息、還沒向 Telegram 確認就當掉時，Telegram 可能再送一次同樣的訊息。

重新啟動後會接續排隊的工作，並補傳已完成的圖片。工作紀錄存放在 `data/jobs/`，工作完成就刪除，超過 24 小時會到期。

TeleChant 產生的檔案都放在 `~/TeleChant/data/`，例如群組與話題的設定、工作流與 Bot 主人。備份或搬到另一台電腦時，先停止 Bot，再複製 `data/` 與同一層的 `.env`。

- 在 macOS 和 Linux，只有你的使用者帳號能讀取這個資料夾。
- `data/` 是 Bot 專用的，不要放自己的檔案，同名的檔案可能會被覆寫。

## 外接硬碟

以下只在 macOS 驗證過。exFAT 或 FAT32 格式的外接硬碟裝不起 Python 環境與 ComfyUI，所以這兩樣仍要放在內建磁碟：

1. 用 [git clone](#用-git-clone-安裝) 把 TeleChant 下載到外接硬碟。
2. 每次啟動前先執行 `export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/telechant"`。
3. 在 `.env` 把 `COMFYUI_DIR` 設成內建磁碟的路徑，並先建立它的上一層資料夾。
4. 執行 `uv run --locked --no-dev bot.py`。

這類磁碟無法限制檔案權限，同一台電腦的其他使用者可能讀得到 token，Bot 啟動時會提醒。

## 移除

先停止 Bot，並備份要保留的東西：`~/TeleChant/` 裡有設定、token，以及由 TeleChant 安裝的 ComfyUI、模型與圖片。刪除後無法復原。安裝時設定過 `TELECHANT_HOME` 的話，下面的 `TeleChant` 資料夾要改成那個位置。

1. 刪除 `~/TeleChant/` 與啟動指令。macOS、Linux：

   ```sh
   rm -rf ~/TeleChant ~/.local/bin/telechant
   ```

   Windows（PowerShell）：

   ```powershell
   Remove-Item -Recurse -Force "$HOME\TeleChant"
   Remove-Item "$HOME\.local\bin\telechant.cmd"
   Get-ChildItem "$HOME\.local\bin\.telechant-home-*" | ForEach-Object { $_.Delete() }
   ```

2. 不再使用 uv 時才需要這一步。其他程式也可能用到它：
   - macOS、Linux：刪除 `~/.local/bin/uv`、`~/.local/bin/uvx`、`~/.local/share/uv`、`~/.cache/uv`、`~/.config/uv`。
   - Windows：刪除 `~\.local\bin` 裡的 `uv.exe`、`uvx.exe`、`uvw.exe`，以及 `%APPDATA%\uv` 與 `%LOCALAPPDATA%\uv`。
3. 還原 PATH。`~/.local/bin` 沒有其他程式時才移除：
   - macOS、Linux：在 `~/.zshenv`、`~/.bashrc`、`~/.bash_profile` 或 `~/.profile` 刪除 `# uv` 以及它下一行的 `export PATH=…`。
   - Windows：在「編輯您的帳戶的環境變數」的 `Path` 移除 `…\.local\bin`。

Bot 本身要到 [BotFather](https://t.me/BotFather) 刪除。

## 開發

用 [git clone](#用-git-clone-安裝) 取得原始碼後執行：

```sh
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

提交前會用 `uv.lock` 鎖定的 Black 版本格式化 Python 檔案。

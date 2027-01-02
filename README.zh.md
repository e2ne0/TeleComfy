# TeleChant 詠動機

[English](README.md) · **繁體中文** · [日本語](README.ja.md)

<img src="docs/images/telechant.gif" width="830" alt="詠動姬拿著手機傳一句話，在畫架前畫出夕陽，把畫折成紙飛機送出去，畫就出現在手機裡。標題 TeleChant，副標題 Chant your magic words anywhere">

傳一句話，用自己電腦上的 ComfyUI 生圖。在 Telegram 的群組裡使用，手機、電腦都可以。

- 每個話題各有自己的設定，直接用按鈕調整模型、步數、解析度與放大。
- 可以再生、微調、高清放大，或下載原尺寸 PNG。
- 圖片與模型都留在你的電腦上。

本專案為獨立開發，與 ComfyUI、Telegram 官方無關。

## 快速開始

詠動姬會教你跑起來。

建議使用 Mac，或先啟動自己的 ComfyUI。在 Windows、Linux 自動安裝 ComfyUI 還在測試。

**macOS、Linux、WSL**：開啟終端機貼上

```sh
curl -LsSf https://telechant.com/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
```

Linux 需要先有 `curl`。

**Windows**：開啟 [Windows Terminal](https://aka.ms/terminal) 貼上

```powershell
irm https://telechant.com/install.ps1 | iex
```

舊的主控台視窗也能用，但只會顯示文字版，看不到詠動姬。

裝好後，輸入：

```sh
telechant
```

不需要先安裝 Python 或 Git，也不需要系統管理員權限。會裝在使用者資料夾的 `TeleChant/`。想先看內容再執行，或用 `git clone` 安裝，請看[安裝與主機](docs/host.zh.md#安裝指令做了什麼)。目前是測試版（beta），更新後設定可能要重做。

中途離開後再輸入 `telechant`，會從沒完成的步驟繼續。

### 1. 選擇語言

<img src="docs/images/1-language.zh.gif" width="830" alt="在終端機用上下鍵選擇語言，再按 Enter 確定">

### 2. 選擇 ComfyUI

<img src="docs/images/2-comfyui.zh.gif" width="830" alt="在清單選正在執行的 ComfyUI，或選擇資料夾、輸入裡面有 main.py 的資料夾路徑。確認位置、版本與圖片存放位置後按 Enter">

已經有 ComfyUI 就先開著，會出現在清單上。**測試階段非常建議使用你自己的 ComfyUI，不會刪除你的輸出圖片、模型與工作流。**

沒有就選「安裝新的 ComfyUI」，需要 Git 時會先問你要不要下載。

使用 ComfyUI Desktop 時，請先開啟 Desktop，等 ComfyUI 啟動後選擇對應的**正在執行的 ComfyUI**。請自行開啟和關閉 Desktop，並在 Desktop 裡管理模型及自訂節點。

### 3. 貼上 Bot token

向 Telegram 官方的 [BotFather](https://t.me/BotFather) 申請，也可以用手機掃描動畫裡的 QR code：

<img src="docs/images/3-token.zh.gif" width="830" alt="在 BotFather 按「開始」，按左下角的 Open，再按 Create a New Bot。填 Bot Name 與結尾是 bot 的英文帳號，按 Create Bot，最後按 Copy 複製 token。回到終端機的輸入框貼上並按 Enter">

看到輸入框後再貼上。Token 等於 Bot 的鑰匙，不要傳給別人。

### 4. 把 Bot 設成私有（可略過）

<img src="docs/images/4-private.zh.gif" width="830" alt="在 BotFather 點你的 Bot，按 Bot Settings，滑到最底打開 Restrict bot usage，再到 Allowed users 加入朋友。設好後在終端機按 Enter，要略過就按 Tab">

開啟後，只有你和名單上的人能使用，最多 10 人。群組成員也要在名單上，人多的群組請略過。

### 5. 登記主人

<img src="docs/images/5-owner.zh.gif" width="830" alt="用手機掃描終端機上的 QR code，在 Telegram 按 Start，電腦顯示綁定成功。不能掃描時，把畫面上的代碼傳給 Bot">

掃描你自己的終端機上顯示的 QR code。

### 6. 加進群組

1. 在 Telegram 建立群組，並在群組資訊的「編輯」開啟「話題」。
2. 在 Bot 的私訊按「新增群組」，再從下方的按鈕選擇群組。選不到時，用訊息裡的連結加入。保留「管理話題」與「刪除訊息」權限。
3. 照群組 General 的提示，按「在主機安裝」。內建的模型約 6.94 GB。

## 開始生圖

建立一個話題，傳送想畫的內容，例如 `a cat sitting by the window`。送出後可以在進度訊息查看工作進度。圖片會回覆在你的訊息下面，用圖片下方的按鈕再生、微調、高清放大或取得原圖。

在 General 傳 `/settings`，可以調整語言、模型與其他設定。只想改一個話題時，在那個話題傳 `/topic_settings`。

尚未綁定共用頻道時，**工作佇列**話題會顯示該群組尚未完成的工作。Bot 儲存共用頻道的綁定後，新的佇列貼文會刊登在頻道，參與群組的成員可透過一般話題中的 Bot 主機狀態面板申請加入。提交者或群組管理員可以在原進度訊息上取消工作。

共用私人頻道是選用功能。已登記的 Bot 主人可以在 Bot 的私訊選單按「設定共用頻道」，確認這個 Bot 已初始化且可查證的所有群組都會共用頻道，再選擇私人頻道。 如果 Telegram 的選擇器只列出現有頻道，請先在 Telegram 新增頻道，把頻道類型設為「私人」，再回到 Bot 選擇該頻道。任何參與群組中符合資格的現有成員，都可以在該群組的一般話題中，按 Bot 主機狀態面板下方的「加入共用佇列頻道」。各參與群組使用同一個申請連結。

頻道會顯示共用佇列。Telegram 會依發文時間排列貼文。請查看各卡片上的狀態與前方工作數，以掌握排隊順序。每筆工作的頻道貼文與原進度訊息會顯示相同的四字元代號。從頻道貼文按「開啟進度訊息」可打開該筆工作的進度訊息。從進度訊息按「開啟共用佇列」可打開該筆工作的頻道貼文。

如果 Telegram 沒有確認訊息已送出，可能會留下沒有連結或工作細節的暫存訊息。Bot 會自動補送一次。如果工作貼文仍未出現，已登記的 Bot 主人可在私訊選單按「修復共用佇列貼文」。

### 自訂工作流

要從 Telegram 傳送新提示詞生圖，請以 TeleChant 內建工作流為起點。修改後儲存為可編輯的 ComfyUI 工作流 JSON，並用它替換 `data/workflow.local.json`。

- 保留一個主要的 `KSampler`，將 `positive` 與 `negative` 輸入各自直接接到不同的 `CLIPTextEncode` 節點。
- 保留各一個主要的 `CheckpointLoaderSimple`、`EmptyLatentImage` 與 `ImageScale`，供模型和尺寸設定使用。內建直出高清分支可以保留第二個 `KSampler`。
- 目前不支援 Flux 與 SD3 工作流結構。如果工作流的結構讓 TeleChant 無法套用提示詞或設定，Bot 會在同一則 Telegram 回覆列出問題與節點。

[生圖與圖片](docs/images.zh.md#自訂工作流)

## 誰能使用

- 沒有設成私有時，群組成員都能使用你的電腦生圖，請只加入信任的群組。
- 預設只有主人能把 Bot 加進群組。第一個群組設定完成後會問你一次，之後可以在 Bot 的私訊更改。
- 只有主人能從 Telegram 安裝或更改電腦上的東西。

要限制到個人，請看[誰能使用 Bot](docs/groups.zh.md#誰能使用-bot)。

## 之後使用

<img src="docs/images/running.zh.gif" width="830" alt="終端機裡的角色在畫架前畫圖，旁邊顯示生圖進度與排隊數量。沒有工作時，角色在吃洋芋片">

| 指令 | 用途 |
|---|---|
| `telechant` | 啟動。按 Ctrl+C 停止 |
| `telechant watch` | Bot 在背景執行時，另開終端機查看狀態。按 q 離開，Bot 會繼續執行 |
| `telechant setup` | 更改語言或 ComfyUI。先停止 Bot |
| `telechant report` | 印出可以貼上回報的安裝摘要 |
| `telechant update` | 更新到最新版本，重新啟動 Bot 後生效。圖片與模型不變，測試版期間設定可能要重做 |

重新啟動後，會接續排隊的工作並補傳已完成的圖片。排隊超過 24 小時的工作會取消。

<details>
<summary>遇到問題</summary>

- **找不到 `telechant`？** 重開終端機。仍找不到時，用安裝完成時畫面上的完整指令。
- **token 失效了？** 重新啟動，照畫面貼上新的。
- **Bot 沒有回應？** 電腦重新開機或關掉終端機後，Bot 就會停止。輸入 `telechant` 重新啟動，使用時讓終端機保持開啟。
- **清單裡沒有你的 ComfyUI？** 等它完全啟動，按 Esc 返回後再進來一次。
- **還沒出現輸入框就貼上 token？** 終端機可能已經把它顯示出來。擔心被看到時，到 BotFather 按 **Revoke** 換一個新的。
- **放在外接硬碟裝不起來？** 請改放電腦的內建磁碟。Mac 的 exFAT 或 FAT32 外接硬碟[需要另外設定](docs/host.zh.md#外接硬碟)。

</details>

## 更多說明

- [群組與權限](docs/groups.zh.md)：主人、管理員、暴雷、內容過濾、純聊天
- [生圖與圖片](docs/images.zh.md)：固定提示詞、自訂工作流、圖片資料夾、圖片轉文字
- [安裝與主機](docs/host.zh.md)：安裝指令的內容、模型、啟動方案、備份、移除、開發

TeleChant 自有原始碼採用 [MIT](LICENSE) 授權。安裝時下載及由主機擁有者自行提供的元件，請見[第三方授權](THIRD_PARTY_LICENSES.md)。

如果你讓其他人透過 Bot 使用自行新增或替換的模型，請先確認模型授權允許這種用法，並依該模型的條款向使用者提供必要的授權資訊，或取得同意。

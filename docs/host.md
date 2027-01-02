# Installation and host setup

**English** · [繁體中文](host.zh.md) · [日本語](host.ja.md) · [Back to the README](../README.md)

## What the install command does

The install command only installs TeleChant. It runs without keyboard input or elevated permissions and leaves the Bot stopped.

1. If [uv](https://docs.astral.sh/uv/) is missing, install it with the official installer.
2. Use uv to set up Python 3.13. Any Python already on your computer is neither used nor changed.
3. Download the latest release, install the required packages, and check that TeleChant can start.
4. Create the `telechant` command. Add its folder to PATH if needed.

To review the script first, download it before running it.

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

The script downloads and runs `https://telechant.com/install.py`, which is the same as the project’s [releases.py](../app/setup/releases.py).

| Location | Contents |
|---|---|
| `~/TeleChant/versions/` | The program, with one folder per version |
| `~/TeleChant/data/` and `.env` | Settings and Bot token |
| `~/TeleChant/ComfyUI/` | ComfyUI installed by TeleChant |
| `~/TeleChant/tools/` | A copy of Git only for TeleChant, if downloaded |
| `~/.local/bin/telechant` | The launcher, named `telechant.cmd` on Windows |

Do not keep your own files in `versions/` or `tools/`. An update or reinstallation may delete them.

On Windows, `~` is `C:\Users\your-name`. To install somewhere else, set the `TELECHANT_HOME` environment variable before running the installer.

If a download is interrupted or fails, run the command again to resume. If `~/TeleChant` already contains other files, the installer stops and leaves them intact.

## Updates

`telechant update` installs the new version and checks that it can start before switching to it. If the update fails, the previous version stays active.

- You can update while the Bot is running. The new version takes effect after a restart.
- TeleChant uses the latest stable release when one is available, or the latest beta otherwise. It never downgrades.
- TeleChant keeps the previous version and deletes older ones. Modified versions are kept, and the screen shows where they are.
- Updates never touch your images or models. The data format may change during beta, so you may need to redo your settings. If the format changes, your settings are first backed up to `~/TeleChant/backups/`.

## Install with git clone

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Git](https://git-scm.com/downloads) first.

```sh
git clone https://github.com/TeleChant/telechant-bot.git
cd telechant-bot
uv run --locked --no-dev bot.py
```

Settings, images, and models are stored in this folder. Use these equivalents for the `telechant` commands in this guide.

| Installed version | git clone |
|---|---|
| `telechant` | `uv run --locked --no-dev bot.py` |
| `telechant watch` | `uv run --locked --no-dev bot.py --watch` |
| `telechant setup` | `uv run --locked --no-dev bot.py --setup` |
| `telechant install` | `uv run --locked --no-dev bot.py --install` |
| `telechant report` | `uv run --locked --no-dev bot.py --report` |
| `telechant update` | `git pull` |

## Supported systems

| | Automatically install a new ComfyUI | Use your own ComfyUI |
|---|---|---|
| Mac (Apple Silicon) | Yes | Yes |
| Linux (AMD, NVIDIA) | In testing | Yes |
| Windows (NVIDIA) | In testing | Yes |
| Windows (AMD) | No | Set `COMFYUI_DIR` to the official ROCm Portable installation |

- uv sets up Python for you. The installed version uses Python 3.13, and a Git checkout supports Python 3.10 or later. A new ComfyUI installation uses its own Python 3.13.
- Installing a new ComfyUI requires Git. If it is missing, macOS and Windows ask whether to download a copy for TeleChant’s use only and leave system settings as they are. On Linux, install Git with your package manager. Git is optional when you use your own ComfyUI.
- If you use your own ComfyUI, the ComfyUI project recommends Python 3.12 through 3.14.
- With your own ComfyUI, TeleChant does not delete or overwrite your existing images, models, or workflows. It only adds the following, which stays in ComfyUI even after you remove TeleChant.
  - Generated images and `TeleChant-Location.txt`, a small file that identifies where images are stored. Both go in `output/TeleChant/`.
  - Models that the owner agrees to install.
  - The `telechant_wd_tagger` node, if the owner agrees to install image tagging. The packages it needs are installed into ComfyUI’s Python environment.
- Desktop manages its source, packages, models, and nodes. Open and close Desktop yourself and choose the GPU in Desktop.
- If a previous installation did not finish and the folder already contains a Python environment, Python 3.10 through 3.14 is supported. If the version is outside that range, setup stops and shows which folder to remove.
- On Windows, open the Bot in [Windows Terminal](https://aka.ms/terminal) to see the character animations. The older console shows a text-only screen. Follow the prompts to enter a number and paste the token.
- To use [WSL](https://learn.microsoft.com/windows/wsl/install) on Windows, open a WSL terminal and run the install command for macOS, Linux, and WSL. So far, installation has been tested on Linux but not inside WSL, and graphics card support in WSL has not been checked.
- Install TeleChant and ComfyUI on the same side. TeleChant in WSL cannot use a ComfyUI installed on Windows, so install a separate one in WSL.
- To use the text-only screen, add `TELECHANT_TEXT=1` to `.env`.
- **Choose a folder** opens a folder picker on macOS only. On other systems or over SSH, paste or drag in the folder path.

## Install models and extras

Only the [Bot owner](groups.md#bot-owner) can install from Telegram, and they must also be an admin of the group.

For Desktop, add a compatible checkpoint, optional upscaler, or compatible WDTagger and PreviewAny in Desktop’s model or custom node manager. Send `/start` to recheck. TeleChant can prepare its own workflows with the available options. Basic image generation needs a checkpoint and can run without the optional extras.

| Item | Size |
|---|---|
| SDXL Base 1.0 (default checkpoint) | About 6.94 GB. The host needs enough memory |
| Real-ESRGAN x4plus (optional upscaler) | About 67 MB |
| WD Tagger v3 (optional image tagging) | About 1.26 GB |

Setup reuses compatible components already available. If no compatible checkpoint is available, it downloads SDXL Base 1.0 from upstream. It downloads optional components from upstream when they’re selected and needed.

- After a group is activated, the owner can send `/start` again at any time to add extras. If everything is installed, the optional setup screen is hidden.
- If disk space is low, TeleChant shows how much more space is needed before it starts a download. Image generation still works if an optional item fails to install.

You can also run the following command on the host. Add `--upscale` or `--tagger` to install an extra.

```sh
telechant install
```

- If only one graphics card can be used, TeleChant uses it automatically. If two or more can be used, the Bot owner can choose one in the terminal or in Telegram.
- You only need to change this choice if two or more cards can be used. Stop the Bot and run `telechant setup`, or select **Graphics card** under **ComfyUI launch profile** in Telegram. Only the Bot owner can change it. The choice takes effect the next time ComfyUI starts.
- On Windows, automatic ComfyUI installation supports NVIDIA cards only. For AMD or Intel, use your own ComfyUI.
- The choice applies when the Bot starts ComfyUI. If you set a device in `COMFY_LAUNCH_ARGS`, that setting takes priority. To switch between NVIDIA and AMD, reinstall ComfyUI.
- You can still use `--backend` to specify the type (`mac`, `nvidia`, `amd`, or `cpu`), or `--gpu` to specify a card by its ID. Generating images on the CPU is slower.

**Damaged workflow or model**
- If the default workflow `data/workflow.local.json` is missing, unreadable, or missing required nodes, the owner can send `/start` to rebuild it.
- If the workflow’s model is missing or damaged, use the same message to choose an installed model or download the default.
- Original files are kept with numbered names such as `data/workflow.old-1.local.json`. Group and topic settings stay as they are, and working workflows are left intact.

If you run into an installation problem, run `telechant report` and paste the output into your report. It lists the graphics cards, how long each step took, and how much was downloaded when measured. The summary contains no paths, usernames, or tokens.

## Set the ComfyUI location

Initial setup and `telechant setup` handle this for you. For a manual or Portable install, edit `~/TeleChant/.env`.

Open ComfyUI Desktop and select its **Running ComfyUI** entry in the terminal. This works with the bundled legacy edition and Desktop-managed builds. TeleChant uses the input and output folders and model options reported by that instance. If its port or either folder changes, run `telechant setup` and confirm the running entry again.

| Setting | What it does |
|---|---|
| `COMFYUI_DIR` | The ComfyUI folder. If unset, a new installation goes in `~/TeleChant/ComfyUI/`. For [Windows Portable](https://docs.comfy.org/installation/comfyui_portable_windows), use the package’s top-level folder or the `ComfyUI` folder inside it |
| `COMFYUI_PORT` | The port, which defaults to `8188`. Desktop’s actual listening port is saved when you select it |
| `COMFY_LAUNCH_ARGS` | Options passed to ComfyUI when it starts |

- If the location or port is set by an external environment variable, change it there.
- TeleChant uses [Comfy CLI](https://docs.comfy.org/comfy-cli/reference) to send jobs to ComfyUI on this computer (`127.0.0.1`). It can use ComfyUI if it is already running.
- When starting ComfyUI, TeleChant first looks for `.venv` or `venv` inside the ComfyUI folder, then for an active ComfyUI environment. For Windows Portable, it checks which GPU the bundled Python supports and uses that Python to start ComfyUI.
- TeleChant uses the image input and output folders reported by the running ComfyUI and keeps using those locations after ComfyUI closes. For manual and Portable installs, TeleChant uses the launch options until ComfyUI first reports those folders. If you start ComfyUI manually and set these folders, use absolute paths.

**Launch profile** — Telegram group creators and admins can open **ComfyUI launch profile** from `/start` and choose **Auto**, **Mac** for Apple Silicon, or **AMD** or **NVIDIA** for Linux or Windows. All groups share this setting. It applies to both manual and automatic starts. Only the registered TeleChant Bot owner can use **🔌 Start**.

**Stopping ComfyUI** — The **⏻ Stop** button and automatic idle shutdown only stop a ComfyUI instance that TeleChant started and has a record of.

## Running without a terminal

Set `TELEGRAM_BOT_TOKEN` in `~/TeleChant/.env`, using [.env.example](../.env.example) as a reference, or set an environment variable with the same name.

When running in a terminal, logs are written automatically to `data/bot.log`. If you run the Bot in the background and redirect output to a file, use `data/bot.log` as well. Create the `data/` folder before the first start.

If you’ve chosen a language in Telegram, that choice takes priority. Otherwise the Bot uses the language selected on the host.

## Restarting and backing up

Stop the running Bot normally and wait for it to exit before starting it again with the same token. If the Bot crashes after processing a message but before acknowledging it to Telegram, Telegram may deliver the same message again.

After a restart, the Bot resumes queued jobs and tries to deliver any remaining usable images from an earlier render. If it cannot recover the original output, the job stays in **Needs recovery** and can be cancelled from its progress message.

Job records are stored in `data/jobs/` and expire after 24 hours. A completed render with a saved record is kept while Telegram can still replay its update, even when no photos were delivered. A successful poll with an offset higher than the update ID lets the Bot delete the completed record.

TeleChant keeps the files it creates in `~/TeleChant/data/`, including group and topic settings, workflows, and the Bot owner record. To back up or move to another computer, stop the Bot first, then copy `data/` and the `.env` file next to it.

- On macOS and Linux, only your user account can read this folder.
- The Bot uses `data/` for its own files. Keep personal files elsewhere, as files with the same name may be overwritten.

## External drives

This setup has been tested only on macOS. External drives formatted as exFAT or FAT32 cannot hold the working Python environment or ComfyUI installation. Keep both on the internal drive.

1. Use [git clone](#install-with-git-clone) to download TeleChant to the external drive.
2. Run `export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/telechant"` before each start.
3. In `.env`, set `COMFYUI_DIR` to a path on the internal drive and create its parent folder first.
4. Run `uv run --locked --no-dev bot.py`.

These drives cannot restrict file permissions. Other users on the same computer may be able to read the token, and the Bot shows a warning when it starts.

## Uninstall

Stop the Bot and back up anything you want to keep. `~/TeleChant/` contains settings, the token, and any ComfyUI installation, models, and images installed or stored there by TeleChant. Deletion cannot be undone. If you set `TELECHANT_HOME` during installation, substitute that folder for `TeleChant` below.

1. Delete `~/TeleChant/` and its launcher. On macOS and Linux, run:

   ```sh
   rm -rf ~/TeleChant ~/.local/bin/telechant
   ```

   On Windows (PowerShell), run:

   ```powershell
   Remove-Item -Recurse -Force "$HOME\TeleChant"
   Remove-Item "$HOME\.local\bin\telechant.cmd"
   Get-ChildItem "$HOME\.local\bin\.telechant-home-*" | ForEach-Object { $_.Delete() }
   ```

2. Remove uv only if you no longer use it. Other programs may also use it.
   - macOS and Linux — Delete `~/.local/bin/uv`, `~/.local/bin/uvx`, `~/.local/share/uv`, `~/.cache/uv`, and `~/.config/uv`.
   - Windows — Delete `uv.exe`, `uvx.exe`, and `uvw.exe` in `~\.local\bin`, plus `%APPDATA%\uv` and `%LOCALAPPDATA%\uv`.
3. Restore PATH. Remove `~/.local/bin` from it only if the folder has no other programs.
   - macOS and Linux — In `~/.zshenv`, `~/.bashrc`, `~/.bash_profile`, or `~/.profile`, delete `# uv` and the `export PATH=…` line below it.
   - Windows — In **Edit environment variables for your account**, remove `…\.local\bin` from `Path`.

Delete the Bot itself in [BotFather](https://t.me/BotFather).

## Development

Get the source with [git clone](#install-with-git-clone), then run the following commands.

```sh
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

Before each commit, Python files are formatted with the version of Black pinned in `uv.lock`.

# TeleChant

**English** · [繁體中文](README.zh.md) · [日本語](README.ja.md)

<img src="docs/images/telechant.gif" width="830" alt="Chantress sends a line from her phone, paints a sunset at her easel, folds the painting into a paper plane, and lets it fly. The picture then appears on her phone. Title TeleChant, subtitle Chant your magic words anywhere">

Send a line of text in a Telegram group to generate an image with ComfyUI on your own computer. You can use Telegram on your phone or computer.

- Each topic has its own settings. Use buttons to change the model, steps, resolution, and upscaling.
- Generate another image, fine-tune it, upscale it, or download the full-size PNG.
- Images and models stay on your computer.

TeleChant is an independent project with no official affiliation with ComfyUI or Telegram.

## Quick start

Chantress will get you up and running.

We recommend using a Mac, or starting your own ComfyUI first. Automatic ComfyUI installation on Windows and Linux is still being tested.

**macOS, Linux, WSL** — Open a terminal and paste this command.

```sh
curl -LsSf https://telechant.com/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
```

On Linux, you need `curl` first.

**Windows** — Open [Windows Terminal](https://aka.ms/terminal) and paste this command.

```powershell
irm https://telechant.com/install.ps1 | iex
```

The older Windows console works too and shows a text-only screen without Chantress.

After installation, run the following command.

```sh
telechant
```

The installer sets up Python as needed and requires no administrator access or Git up front. It installs into `TeleChant/` in your home folder. To review the installer before running it or to install with `git clone`, see [Installation and host setup](docs/host.md#what-the-install-command-does). TeleChant is in beta, and you may need to set it up again after an update.

If you leave setup partway through, run `telechant` again to resume where you left off.

### 1. Choose a language

<img src="docs/images/1-language.en.gif" width="830" alt="Use the up and down arrow keys in the terminal to choose a language, then press Enter">

### 2. Choose ComfyUI

<img src="docs/images/2-comfyui.en.gif" width="830" alt="Select Running ComfyUI or Choose a folder, or enter the path to the folder containing main.py. Check the location, version, and where images will be saved, then press Enter">

If you already have ComfyUI, keep it running so it appears in the list. **During the beta, we strongly recommend using your own ComfyUI. Your output images, models, and workflows will not be deleted.**

Otherwise, choose **Install a new ComfyUI**. If Git is needed, TeleChant asks before downloading it.

For ComfyUI Desktop, open the Desktop app, wait for ComfyUI to start, then choose its **Running ComfyUI** entry. Open and close Desktop yourself. Prepare models and custom nodes in Desktop.

### 3. Paste your Bot token

Get a token from Telegram’s official [BotFather](https://t.me/BotFather). You can also scan the QR code in the animation with your phone.

<img src="docs/images/3-token.en.gif" width="830" alt="In BotFather, tap START, then Open at the bottom left and Create a New Bot. Enter a Bot Name and a username ending in bot, using English letters. Tap Create Bot, then Copy to copy the token. Paste it into the terminal input field and press Enter">

Wait for the input field before pasting. The token is the key to your Bot, so keep it private.

### 4. Make the Bot private (optional)

<img src="docs/images/4-private.en.gif" width="830" alt="In BotFather, tap your Bot, then Bot Settings. Scroll to the bottom and turn on Restrict bot usage, then add friends under Allowed users. Press Enter in the terminal when done, or Tab to skip">

Once enabled, only you and people on the list can use the Bot, with a limit of 10 people. Group members must also be on the list. Skip this step for larger groups.

### 5. Link the owner

<img src="docs/images/5-owner.en.gif" width="830" alt="Scan the terminal's QR code with your phone and tap Start in Telegram. The terminal shows You're the owner! If you can't scan it, send the displayed code to the Bot">

Scan the QR code shown in your own terminal.

### 6. Add the Bot to a group

1. Create a Telegram group. In the group info, open **Edit** and turn on **Topics**.
2. In a private chat with the Bot, tap **Add group** and choose a group using the button below. If you can’t select it, use the link in the message. Keep the **Manage Topics** and **Delete Messages** permissions.
3. Follow the prompt in the group’s General topic and tap **Install on host**. The built-in model is about 6.94 GB.

## Generate your first image

Create a topic and send a description such as `a cat sitting by the window`. You can follow the job in its progress message. The image appears as a reply to your message. Use the buttons below it to generate another with **🎲 Generate 1 more**, make adjustments with **Tune**, upscale with **✨ High-res redraw**, or get the full-size image with **📎 Send original**.

Send `/settings` in General to change the language, model, and other settings. To change just one topic, send `/topic_settings` in that topic.

Without a shared Channel binding, the **Jobs** topic shows the group’s active jobs. Once the Bot has saved a shared Channel binding, new queue posts appear in the Channel and members apply from the Bot’s host status panel in General. The submitter or a group admin can cancel a job from its original progress message.

The shared private Channel is optional. The registered Bot owner can select **Set up shared Channel** in the Bot’s private menu, confirm that all initialized groups the Bot can verify will share it, then choose a private Channel. If the picker only lists existing Channels, use Telegram’s **New Channel** action, set the Channel type to **Private**, then return to the Bot and select it. Eligible current members of any participating group can use **Join queue channel** below the Bot’s host status panel in that group’s General topic. Every participating group uses the same application link.

The Channel shows the shared queue. Telegram keeps posts in posting order. Use the status and the number of jobs ahead shown on each card to follow the queue. Each entry and its original progress message show the same four-character job reference. From the Channel entry, **Open progress** opens that job’s progress message. From the progress message, **Open shared queue** opens that job’s exact Channel post.

If Telegram doesn’t confirm a send, a neutral placeholder may remain without a link or job details. The Bot tries one automatic replacement. If a Channel job post is still missing, the registered owner can use **Repair shared queue posts** in the Bot’s private menu.

### Custom workflows

For new images from Telegram prompts, start from the built-in TeleChant workflow. Save changes as an editable ComfyUI workflow JSON and use it as `data/workflow.local.json`.

- Keep one main `KSampler` and connect its `positive` and `negative` inputs directly to separate `CLIPTextEncode` nodes.
- Keep one main `CheckpointLoaderSimple`, `EmptyLatentImage`, and `ImageScale` for model and size settings. The built-in direct high-resolution branch can keep its second `KSampler`.
- Flux and SD3 workflow structures are currently unsupported. If TeleChant cannot fill in the workflow because of its structure, it lists the problems and affected nodes in one Telegram reply.

[Generating and managing images](docs/images.md#custom-workflows)

## Who can use TeleChant

- With private mode off, group members can use your computer to generate images. Add the Bot only to groups you trust.
- By default, only the Bot owner can add it to groups. The Bot asks about this once after the first group is set up. You can change it later in a private chat with the Bot.
- Only the Bot owner can install or change things on the computer from Telegram.

To limit access to specific people, see [Who can use the Bot](docs/groups.md#who-can-use-the-bot).

## Day-to-day use

<img src="docs/images/running.en.gif" width="830" alt="Chantress paints at an easel in the terminal while the screen shows generation progress and the number of queued jobs. When idle, she eats potato chips">

| Command | What it does |
|---|---|
| `telechant` | Starts the Bot. Press Ctrl+C to stop it |
| `telechant watch` | Opens the status screen in another terminal while the Bot runs in the background. Press q to leave the screen and keep the Bot running |
| `telechant setup` | Changes the language or ComfyUI. Stop the Bot first |
| `telechant report` | Prints a shareable installation summary |
| `telechant update` | Updates to the latest version. Restart the Bot to use it. Images and models are kept, but you may need to redo your settings during beta |

After a restart, the Bot resumes queued jobs and sends finished images it had yet to deliver. Jobs queued for more than 24 hours are cancelled.

<details>
<summary>Troubleshooting</summary>

- **Can’t find `telechant`?** Reopen the terminal. If it still can’t find the command, run the full command shown at the end of installation.
- **Token no longer works?** Restart the Bot and follow the prompt to paste a new one.
- **Bot not responding?** The Bot stops if you restart the computer or close the terminal. Run `telechant` again and keep the terminal open while using it.
- **ComfyUI isn’t in the list?** Wait for it to finish starting. Press Esc to go back, then open the list again.
- **Pasted a token before the input field appeared?** The terminal may have displayed it. If someone might have seen it, use **Revoke** in BotFather to get a new one.
- **Can’t install on an external drive?** Use your computer’s internal drive. External exFAT or FAT32 drives on Mac [need extra setup](docs/host.md#external-drives).

</details>

## Learn more

- [Groups and permissions](docs/groups.md) — Bot owner, admins, spoilers, content filtering, and chat-only mode
- [Generating and managing images](docs/images.md) — Required prompts, custom workflows, image folders, and image to text
- [Installation and host setup](docs/host.md) — What the installer does, models, launch profiles, backups, removal, and development

TeleChant’s own source is released under the [MIT license](LICENSE). See [Third-party licenses](THIRD_PARTY_LICENSES.md) for components downloaded during setup or supplied by the host owner.

If you let others use the Bot with models you added or substituted, first check that each model’s license permits that use. Follow the model’s terms for providing required license information to users or obtaining their consent.

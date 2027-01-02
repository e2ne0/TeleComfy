# Third-party licenses

This inventory covers the TeleChant source release and the components its bootstrap and guided host setup can download. The [TeleChant source license](LICENSE) applies to TeleChant's own source. Upstream components and user-supplied files have their own notices and terms.

## Included with the TeleChant source

- The source release includes the [TeleChant WDTagger node](app/custom_nodes/telechant_wd_tagger/__init__.py) and its [dependency declaration](app/custom_nodes/telechant_wd_tagger/requirements.txt). When guided setup needs that node, it copies the node into ComfyUI's custom nodes directory. ComfyUI loads it in its own process, where it uses ComfyUI APIs, PyTorch, and timm.
- ComfyUI, the comfy-cli wheel, managed Python builds, portable Git archives, and model weights come from separate downloads. Python environments are created on the host. The model section below links to the full English SDXL license for the exact downloaded revision.

## Bootstrap and engine downloads

| Component | Version and source | Upstream license or notices |
| --- | --- | --- |
| uv | The bootstrap reuses a suitable installed uv or downloads Astral's [uv 0.14.0 installer](https://github.com/astral-sh/uv/releases/tag/0.14.0). The Bot's Python lock also includes [uv 0.14.0](https://pypi.org/project/uv/0.14.0/) through comfy-cli. | [MIT](https://github.com/astral-sh/uv/blob/main/LICENSE-MIT) or [Apache 2.0](https://github.com/astral-sh/uv/blob/main/LICENSE-APACHE) |
| CPython | The bootstrap asks uv for managed Python 3.13. Automatic ComfyUI setup also requests managed Python 3.13 if it needs to create a workspace environment. The patch and build depend on the platform and [uv's managed Python selection](https://docs.astral.sh/uv/concepts/python-versions/#managed-python-versions). A compatible workspace interpreter can be reused. | [Python 3.13 license and notices](https://docs.python.org/3.13/license.html) and [python-build-standalone notices](https://github.com/astral-sh/python-build-standalone#license) |
| ComfyUI | Automatic engine setup checks out [ComfyUI v0.50.0 at commit `908b255d84823bcd8449ce149bdd1ef3706a6490`](https://github.com/Comfy-Org/ComfyUI/commit/908b255d84823bcd8449ce149bdd1ef3706a6490). An existing ComfyUI installation can be selected instead. | [GPLv3 at the pinned commit](https://github.com/Comfy-Org/ComfyUI/blob/908b255d84823bcd8449ce149bdd1ef3706a6490/LICENSE) |
| comfy-cli | The release installer downloads the locked [comfy-cli 1.33.0 package from PyPI](https://pypi.org/project/comfy-cli/1.33.0/) into the Bot environment. TeleChant invokes its public command-line interface. | [GPLv3 at v1.33.0](https://github.com/Comfy-Org/comfy-cli/blob/v1.33.0/LICENSE) |
| System Git | Automatic ComfyUI setup uses a suitable Git already installed on the host when available. On Linux, obtain Git from the system package manager if needed. The version follows the installed distribution. | [Upstream Git COPYING](https://github.com/git/git/blob/master/COPYING) and the installed distribution's notices |
| MinGit | On Windows, guided setup can download MinGit 2.56.1.2 for x64 or ARM64 if it needs Git. Both archives come from [Git for Windows v2.56.1.windows.2](https://github.com/git-for-windows/git/releases/tag/v2.56.1.windows.2). | [Git for Windows COPYING](https://github.com/git-for-windows/git/blob/v2.56.1.windows.2/COPYING), [MinGit packaging information](https://gitforwindows.org/mingit.html), and notices in the selected archive |
| Dugite Native | On macOS, guided setup can download the Intel or Apple Silicon archive from [Dugite Native v2.56.1-1](https://github.com/desktop/dugite-native/releases/tag/v2.56.1-1) if it needs Git. | [Dugite Native license](https://github.com/desktop/dugite-native/blob/v2.56.1-1/LICENSE.md), [Git v2.56.1 COPYING](https://github.com/git/git/blob/v2.56.1/COPYING), and notices in the selected archive |

## Model downloads

| Model or data | When it is downloaded | Upstream license or notices |
| --- | --- | --- |
| Stability AI SDXL Base 1.0 | Guided setup may download `sd_xl_base_1.0.safetensors` when setup needs a default checkpoint and finds no usable installed candidate, or when the owner chooses the download during model repair. It uses Stability AI's Hugging Face revision [`462165984030d82259a11f4367a4eed129e94a7b`](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/tree/462165984030d82259a11f4367a4eed129e94a7b). | [Bundled English license](app/licenses/sdxl-LICENSE.md) · [CreativeML Open RAIL++-M, full English terms at the pinned revision](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/462165984030d82259a11f4367a4eed129e94a7b/LICENSE.md), including the use restrictions in Attachment A |
| Real-ESRGAN x4plus | The optional upscaler setup may download `RealESRGAN_x4plus.safetensors` when it needs an upscaler and finds no usable one. The download comes from Comfy-Org's Hugging Face conversion at revision `5fd49b7b278836f48af63ecd314d0f98ab336105`. | [Conversion model card, marked BSD-3-Clause](https://huggingface.co/Comfy-Org/Real-ESRGAN) and [original Real-ESRGAN license](https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE) |
| SmilingWolf WD EVA02-Large Tagger v3 | Optional image tagging setup downloads missing `model.safetensors` and `selected_tags.csv` when it uses TeleChant's WDTagger node. Both files come from the same [Hugging Face revision `b25b82a03f7282e41aa2f257a52c7583b710bd1c`](https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/tree/b25b82a03f7282e41aa2f257a52c7583b710bd1c). A compatible WDTagger already installed in the workspace may be reused. | [Pinned model card, marked Apache-2.0](https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/blob/b25b82a03f7282e41aa2f257a52c7583b710bd1c/README.md) and [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) |

## Main locked Bot packages

The release installer resolves the Bot environment from [`uv.lock`](uv.lock) with development dependencies excluded. The lock records the complete package and artifact list, including Python and platform markers. The table lists the direct Bot dependencies and selected dependencies of comfy-cli and the Telegram client.

| Package and locked version | Upstream license or notices |
| --- | --- |
| [comfy-cli 1.33.0](https://pypi.org/project/comfy-cli/1.33.0/) | [GPLv3](https://github.com/Comfy-Org/comfy-cli/blob/v1.33.0/LICENSE) |
| [python-telegram-bot 22.8](https://pypi.org/project/python-telegram-bot/22.8/), with its SOCKS extra | [LGPL-3.0-only](https://github.com/python-telegram-bot/python-telegram-bot/blob/v22.8/LICENSE) |
| [Pillow 12.3.0](https://pypi.org/project/pillow/12.3.0/) on Python below 3.11, [13.0.0](https://pypi.org/project/pillow/13.0.0/) on Python 3.11 and above | [Pillow license and component notices](https://github.com/python-pillow/Pillow/blob/main/LICENSE), identified as MIT-CMU in the package metadata |
| [python-dotenv 1.2.5](https://pypi.org/project/python-dotenv/1.2.5/) | [BSD-3-Clause](https://github.com/theskumar/python-dotenv/blob/main/LICENSE) |
| [Segno 1.6.6](https://pypi.org/project/segno/1.6.6/) | [BSD-3-Clause](https://github.com/heuer/segno/blob/1.6.6/LICENSE) |
| [HTTPX 0.28.1](https://pypi.org/project/httpx/0.28.1/) | [BSD-3-Clause](https://github.com/encode/httpx/blob/0.28.1/LICENSE.md) |
| [psutil 7.2.2](https://pypi.org/project/psutil/7.2.2/) | [BSD-3-Clause](https://github.com/giampaolo/psutil/blob/master/LICENSE) |
| [comfy-sdk 0.9.0](https://pypi.org/project/comfy-sdk/0.9.0/) | [MIT](https://github.com/Comfy-Org/comfy-python-sdk/blob/main/LICENSE) |
| [GitPython 3.2.1](https://pypi.org/project/gitpython/3.2.1/) | [BSD-3-Clause](https://github.com/gitpython-developers/GitPython/blob/main/LICENSE) |
| [Cookiecutter 2.7.1](https://pypi.org/project/cookiecutter/2.7.1/) | [BSD-3-Clause](https://github.com/cookiecutter/cookiecutter/blob/main/LICENSE) |
| [Requests 2.34.2](https://pypi.org/project/requests/2.34.2/) | [Apache 2.0](https://github.com/psf/requests/blob/main/LICENSE) |
| [Rich 15.0.0](https://pypi.org/project/rich/15.0.0/) | [MIT](https://github.com/Textualize/rich/blob/main/LICENSE) |
| [imageio-ffmpeg 0.8.2](https://pypi.org/project/imageio-ffmpeg/0.8.2/) | [BSD-2-Clause for the Python wrapper](https://github.com/imageio/imageio-ffmpeg/blob/main/LICENSE). Its platform wheels can include an FFmpeg executable. See [how upstream selects those binaries](https://github.com/imageio/imageio-ffmpeg#ffmpeg-binaries) and [FFmpeg's build-specific terms](https://ffmpeg.org/legal.html). |

## ComfyUI workspace packages and GPU or OS components

Setup resolves [the requirements at the pinned ComfyUI commit](https://github.com/Comfy-Org/ComfyUI/blob/908b255d84823bcd8449ce149bdd1ef3706a6490/requirements.txt) in the selected ComfyUI Python environment, independently of the Bot environment defined in [`uv.lock`](uv.lock). The upstream requirements include exact pins, version ranges, and unpinned entries.

| Component | Version or selection | Upstream license or notices |
| --- | --- | --- |
| ComfyUI frontend | [`comfyui-frontend-package==1.62.3`](https://pypi.org/project/comfyui-frontend-package/1.62.3/) | [GPLv3](https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/LICENSE) |
| ComfyUI workflow templates | [`comfyui-workflow-templates==0.11.145`](https://pypi.org/project/comfyui-workflow-templates/0.11.145/) | [MIT](https://github.com/Comfy-Org/workflow_templates/blob/main/LICENSE) |
| ComfyUI embedded docs | [`comfyui-embedded-docs==0.5.21`](https://pypi.org/project/comfyui-embedded-docs/0.5.21/) | [GPLv3](https://github.com/Comfy-Org/embedded-docs/blob/main/LICENSE) |
| comfy-aimdo and comfy-kitchen | [`comfy-aimdo==0.6.2`](https://pypi.org/project/comfy-aimdo/0.6.2/) and [`comfy-kitchen==0.2.45`](https://pypi.org/project/comfy-kitchen/0.2.45/) | [comfy-aimdo GPLv3](https://github.com/Comfy-Org/comfy-aimdo/blob/master/LICENSE) and [comfy-kitchen Apache 2.0](https://github.com/Comfy-Org/comfy-kitchen/blob/main/LICENSE) |
| PyTorch, torchvision, and torchaudio | During automatic setup, the OS and selected hardware backend determine which PyTorch wheels comfy-cli requests. CPU and Apple Silicon use the PyTorch CPU and nightly CPU indexes, respectively, as extra sources. NVIDIA on Linux or Windows uses a CUDA wheel index selected for the driver, and AMD on Linux uses the ROCm 7.2 index by default. Wheel versions vary. | [PyTorch license](https://github.com/pytorch/pytorch/blob/main/LICENSE), [torchvision license](https://github.com/pytorch/vision/blob/main/LICENSE), [torchaudio license](https://github.com/pytorch/audio/blob/main/LICENSE), and the notices in the selected wheels |
| timm | Optional dependencies for the bundled WDTagger are installed into the ComfyUI environment if timm is unavailable. The node declares [`timm>=1.0.32`](app/custom_nodes/telechant_wd_tagger/requirements.txt). | [Apache 2.0](https://github.com/huggingface/pytorch-image-models/blob/main/LICENSE) |
| GPU runtimes, drivers, and OS components | The host owner obtains OS updates, GPU drivers, and any standalone CUDA or ROCm toolkit through the OS or hardware vendor. The selected wheels may include their own runtime libraries. Apple Silicon uses the host's Metal/MPS support, and a compatible existing Windows installation can supply DirectML. | [NVIDIA CUDA terms](https://docs.nvidia.com/cuda/eula/index.html), [AMD ROCm licenses](https://rocm.docs.amd.com/en/latest/about/license.html), [Apple software terms](https://www.apple.com/legal/sla/), and [Microsoft's torch-directml package and notices](https://pypi.org/project/torch-directml/) |

See the [public installation reference for comfy-cli 1.33.0](https://github.com/Comfy-Org/comfy-cli/blob/v1.33.0/README.md#installing-comfyui) for the install command and its options. For native libraries and binaries included in a wheel or portable archive, use the notices for the artifact actually installed.

## Components supplied by the host owner

With an existing workspace, ComfyUI Desktop, or Windows Portable, the host owner supplies that installation and its accompanying files. Desktop manages its own engine, environment, models, and nodes. An existing checkpoint, upscaler, or compatible tagger may be used when one is available. For user-added models, LoRAs, custom nodes, and workflows, see the notices and terms from their respective sources.

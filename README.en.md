# Virtual-lover · a companion who lives on your computer

[中文](README.md) · [Operations guide](docs/运维.md) · [Data and privacy](docs/privacy.md) · [Security](SECURITY.md) · [Release status](docs/release-status.md)

**Current version: [0.2.0 source candidate](src/console/VERSION)** · [Changelog](CHANGELOG.md)

Virtual-lover is a local, single-user QQ companion with conversation, memory, and controlled interactions. The companion account only talks to the bound primary account in a direct conversation between friends. The optional office tools work on documents and spreadsheets in a dedicated directory.

## Get the current source

Use the [default `main` branch](https://github.com/m0shy/virtual-lover/tree/main) or [download the `main` source ZIP](https://github.com/m0shy/virtual-lover/archive/refs/heads/main.zip). The `v0.1.0` entry on the Releases page is a historical archive. Its installation instructions do not apply to current source.

**The source ZIP is not a Windows installer.** There is no signed installer validated in a real deployment. Evaluate the source in an isolated environment with synthetic data. Do not overwrite an existing installation, sign in with a real QQ account, or roll back with an old ZIP.

## Before you start

- The target is Windows 10/11 x64 with Docker Desktop in Linux-container mode. Use a separate VM or engine for acceptance testing. A different checkout path alone does not isolate a Compose project.
- For a reviewed source checkout, reconstruct and verify `vendor/verified/` first. An authenticated release should include the verified bundle. See the [component notes](vendor/README.md) and [operations guide](docs/运维.md).
- Check program and private-data ACLs before running `安装.bat`. The console is the only published service, bound to IPv4 loopback at <http://127.0.0.1:8080> by default. Read its access token locally with `scripts/console-token.ps1`. Anonymous browser sessions cannot read the token or perform initial setup.
- A fresh install includes no maintainer API keys, accounts, QQ binding, or private persona. Access credentials are generated locally; configure models and personas in your own console. Model URLs are limited to the registered DeepSeek, OpenAI, and Volcengine Ark endpoints. Prompts and any material sent for inference go to the selected provider.

## Daily use

| Task | Entry point |
| --- | --- |
| Install, start, stop | `安装.bat`, `启动.bat`, `停止.bat`. Startup builds and verifies the candidate and stops on a failed build instead of falling back to an old image. |
| Models and QQ binding | Use the local console. The server asks for the access token again before sensitive changes. NapCat uses an unofficial QQ protocol and carries an account risk. |
| Office files | Only files under `data/office/`. QQ read access is opt-in and remains read-only. Every export or edit creates a new file under `_virtual_lover_out/` after re-entering the token in the local console. |
| Back up or restore | `备份.bat` / `恢复.bat`. Both leave the stack stopped. Backup passwords are entered without echo. A legacy backup without a manifest can be inspected, not restored directly. |
| Troubleshoot | Record the first clear failure and the build identity. Do not delete volumes or mix files from the live installation into a test checkout. |

Office tools support limited TXT, CSV/TSV, DOCX, and XLSX work; they do not execute macros or calculate Excel formulas. QQ Zone, general-purpose DeepSeek Harness access, local model/voice launchers, marketplace installs, and direct upstream management proxies are not enabled in this candidate.

## Data and licensing

Keep `data/`, `backups/`, and `.env` private and out of version control. The build uses the verified component bundle, not the historical vendor worktrees. The runtime checks the real plugin volume at startup; its marker alone is not evidence of integrity. Bundle hashes are not release signatures or a complete inventory of container dependencies.

The current integrated version is licensed under [AGPL-3.0](LICENSE). Earlier MIT releases and material retained from them keep the [original copyright and license notice](LICENSES/Virtual-lover-legacy-MIT.txt); existing MIT grants are unaffected. Third-party components retain their [own licenses](LICENSES/THIRD-PARTY.md). NapCat is downloaded at installation rather than distributed in this repository, and its license prohibits commercial use. Do not use the program for impersonation, fraud, or bulk outreach.

See [Contributing](CONTRIBUTING.md) before submitting changes. Post only sanitized details in public issues and [report security issues privately](SECURITY.md#reporting-a-vulnerability).

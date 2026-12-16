# ansi Assistant

Create personal agents on your laptop. Give each a job, a model and an optional routine. Return to the same conversation after a restart.

Assistant is a standalone web app on [ansi](https://github.com/rlouf/ansi). The web service and journal run locally. Your chosen model can run locally or with a hosted provider.

![Two agents and a real reply from a local model](docs/workspace-1350.png)

## Install

On Apple Silicon macOS or Linux (x86-64 or ARM64), use [Homebrew](https://brew.sh/).

```sh
brew install rlouf/tap/ansi-assistant
cd ~/your-project
ansi-assistant setup
```

You can also unpack a [standalone release](https://github.com/rlouf/ansi-assistant/releases/latest) for your platform and run its `bin/ansi-assistant`. Keep the extracted directory together. Both distributions include a private Python and matching ansi tools. Only the Assistant launcher needs to be on PATH. With either distribution omit the leading `./` from checkout commands below.

Live setup requires vfkit on Apple Silicon (installed by Homebrew), or Linux with KVM and QEMU. On Ubuntu install `qemu-system-x86` for x86-64, or `qemu-system-arm ipxe-qemu` for ARM64. The first live setup downloads the matching VM kernel and initramfs and verifies their SHA-256. Run the bare command for a demo without a VM.

## First conversation

Use a private terminal on Apple Silicon macOS or Linux (x86-64 or arm64), with Python 3.10+ and system time zones. From this checkout run

```sh
./ansi-assistant setup
```

This checks for ansi 0.11.0. If needed, it asks before installing a checksum-verified copy under `~/.local/share/ansi-assistant/`. It leaves your PATH and shell profile alone. Setup uses VM tools by default. Install vfkit on Apple Silicon or QEMU and KVM on Linux before starting.

1. Paste the terminal’s unlock code into the browser. Rerunning the command shows the address and code for the running service.
2. Choose **Create your own agent**. Try “Planning partner” with the instructions “Help me write a short plan using only the text I supply. Respond in plain text without any tools.”
3. Pick an existing model profile. If you need one, run `./ansi-assistant login` in a terminal to choose a provider, then click **Refresh profiles**. Enter credentials only in the provider setup flow. Assistant saves the selected profile name and leaves your default unchanged.
4. Keep **On demand**, review the agent file and choose **Open workspace**. Read the live access prompt. Approval checks your profile with the provider and starts the runtime. Checks and subsequent runs may incur charges.
5. Click **Draft a two-item plan** to fill the message box. Review and send it. Ask “What’s my project’s name?” in the same chat. Switch agents to start a separate conversation.

You can close the tab or terminal. The service stays up until stopped or the computer shuts down. Rerun the same command after a reboot. To use a different port, add `--port 3790` on first start. Add `--no-open` to skip opening the browser.

## Manage agents in Markdown

The web service watches `.ansi/agents/*.md` in the directory where you launch it. You can also specify a project with `./ansi-assistant setup --project ~/work/planning`. Use the same project for status, restart and stop. The project directory must exist. On the first launch after upgrading, Assistant copies existing definitions into the selected project where filenames are free. Review these files before committing them to Git.

Create `.ansi/agents/researcher.md` in your editor. Replace `my-profile` with a configured model profile.

```markdown
---
name: Researcher
model: my-profile
schedules:
  - cron: "0 9 * * 1-5"
    timezone: Europe/Paris
    catchup: latest
---
Review the material I provide and cite the source for each claim.
```

- Omit `schedules` for on-demand work. Use one daily (`*`), weekday (`1-5`) or Monday (`1`) schedule using the indentation above. The default time zone is UTC. The header accepts Assistant’s YAML subset, including optional `enabled: false`. Use lowercase filenames with letters, digits, hyphens or underscores. The filename identifies the agent and its private history.
- After an editor save or Git pull, the UI refreshes within a few seconds. New and externally changed agents in live mode start paused, even with `enabled: true`. Review the instructions, model and routine, then choose **Resume** to approve. If a profile is missing, choose **Edit** first. Invalid files display an error and stop live work until corrected. Sync waits for an active turn to finish.
- Personal agents in `~/.ansi/agents/` are available across projects. A project file with the same filename wins. Editing a personal definition through the UI creates a local override. Delete the override to reveal the personal version. Remove personal files directly in your editor.
- UI changes to definitions write normalized Markdown and may replace comments or custom formatting. Notes, conversations, approvals and session data stay private. Removing a file keeps history so restoring the filename brings it back. Use a new filename for unrelated work.
- Each project has separate private data per mode. The first project uses the paths below. Additional projects use `~/.local/share/ansi-assistant/projects/<id>/<mode>/`. Choose a different port to run a second project concurrently. Modes in the same project share Markdown, so use a separate project for experiments with demo-only calendar grants.

## Try it offline

```sh
./ansi-assistant
./ansi-assistant export > assistant.html
```

The first command launches the demo on loopback. The second builds a portable HTML file from the same UI sources. Open that file in a browser to try the setup and sample conversations without a service. The HTML stores changes in browser storage when available. It contains no workspace data. Neither demo contacts a model.

The demo writes real Markdown definitions. **Download .md** includes instructions, model, schedules and any preview calendar grant. Review these settings before sharing or loading a file elsewhere. Notes and chat history stay out of the download.

## Upgrading from a previous chat-only installation

Stop any running chat-only service with the previous launcher before upgrading. The new launcher rejects the old flag. It leaves the old private `chat/` data and journal untouched. Live work uses a separate directory and requires VM access. Review any shared Markdown definitions before enabling them.

## Manage the service

| Mode | Start or resume | Port | Data directory under `~/.local/share/ansi-assistant` |
| --- | --- | --- | --- |
| Demo | `./ansi-assistant` | 3784 | `demo/` |
| Real model with VM tools | `./ansi-assistant setup --live` | 3785 | `live/` |

Use matching mode flags for each command. Omit the flag for the demo.

```sh
./ansi-assistant status --live
./ansi-assistant restart --live
./ansi-assistant stop --live
```

Use `serve` to run in the foreground. An optional `--data PATH` must point to a dedicated private directory (mode 0700). Each directory belongs to one mode. Stopping Assistant also stops its own scheduler. Other ansi session databases are independent.

**VM mode** lets agents run commands and modify files in the shared Assistant project. Use a trusted machine. Install vfkit on Apple Silicon or [QEMU and KVM](https://github.com/rlouf/ansi/blob/main/crates/shell/LINUX.md) on Linux. Run `ansi-assistant doctor` to check the host, boot files, journal, model credentials and runtime status. An available web service can still be waiting for its first enabled agent.

## Models and recovery

Run `ansi-assistant login` in a private terminal. Press enter for native `ansi init`, choose `codex` to reuse a file-backed ChatGPT login (including a custom `CODEX_HOME`), or choose `compatible` for an OpenAI-compatible endpoint. Enter the profile name and provider model ID. Use an HTTPS base URL like `https://example.com/v1` or loopback HTTP for local inference. Keys go through hidden input to ansi, which stores them in its private model file. Leave the key blank for a local endpoint without authentication. Click **Refresh profiles** afterward.

`ansi-assistant doctor --profile NAME` sends a live provider check that can incur charges. Send a message in the UI for an end-to-end agent check. If setup is interrupted, fix the reported prerequisite and repeat setup with the same project and data directory. Before upgrading, stop the service and back up the entire private data directory together with your Markdown.

Assistant checks its last saved journal event before resuming work. If the journal is missing or mismatched, stop the service and restore the matching data directory, including `state.json` and `sessions.sqlite`. Pending messages are never replayed automatically. After five minutes without recorded progress, inspect the journal before choosing **Cancel turn** or **Stop waiting**. The latter releases a stalled reservation only when no worker, active session or unread reply is visible. It starts a fresh session on the next message.

## Always on with Linux systemd

Use a persistent project directory. Configure a model first. The service uses your systemd user account and needs its own KVM access and persistent credentials. A key exported only in an interactive shell will be unavailable. Enable lingering if you want your user services to start at boot and survive logout.

```sh
ansi-assistant stop --live
loginctl enable-linger "$USER"
ansi-assistant setup --always-on
ansi-assistant status --live
```

Use the same project directory or `--project` for each command. The unlock code appears in the private terminal. The service stays on loopback. `stop --live` stops it until the next start or login. `disable-service` stops and removes the managed unit, leaving account-wide lingering unchanged. Before upgrading or moving the installation, run `disable-service` and repeat `setup --always-on` afterward to refresh the executable path.

## Keep a routine

After a reply, choose **Make this a routine**. Review the agent’s instructions and include the context each run needs. A scheduled run starts separately from the chat. The app leaves the transcript and private notes out of the instructions. Choose weekdays, every day or Mondays in the displayed time zone. Review the Markdown and save. Live schedules can call your model with the browser closed.

The ansi scheduler runs the most recent missed occurrence once when it catches up. A sleeping laptop cannot deliver an on-time alert. Use **Runs** to inspect the five most recent scheduled results, **Pause** to disable the agent, or **Edit → On demand** to remove the schedule.

## Privacy and limits

- Keep the service on its loopback address. Anyone with the browser code or access to your OS account can use the workspace. A restart rotates the code. Keep terminal output private.
- Think of agents as separate chats in one shared project. In VM mode they can see files in that project. The app grants no integration plugins. Calendar and Telegram in the demo are simulations.
- State, setup drafts, private notes and the ansi journal are local plaintext. Model checks, restarts of a configured live workspace, messages and routines may contact the provider. Keep secrets out of instructions and messages.
- One browser-initiated live turn runs at a time. Cancel from the chat, or reopen it to check the journal before retrying. Changing a definition starts a new conversation on the next message and leaves earlier messages visible. **Clear chat** removes the web history. The runtime keeps its journal.
- v0 covers setup, chat and routines. Third-party account integrations, external watches and agent publishing are outside this version.

See [development and verification](docs/development.md) for tests, screenshots, runtime details and recovery.

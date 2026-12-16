# Development and verification

## Build standalone archives

Use Python 3.12+ and run `python3 packaging/build.py` from the checkout. Use `--target` to select `aarch64-apple-darwin`, `aarch64-unknown-linux-gnu` or `x86_64-unknown-linux-gnu`. The builder verifies the pinned python-build-standalone interpreter and ansi archives before extraction. It writes the archive and checksum under `dist/`. Check each native package with `bin/ansi-assistant --version`, `export` and a demo start/stop after moving the folder. Publish the exact tested bytes and use their SHA-256 in the Homebrew tap.

## Run the checks

Use Python 3.10 or newer. The checkout launcher and the default tests use the standard library. The tests use temporary workspaces and loopback sockets.

```sh
make test
make export
```

For the package build use [uv](https://docs.astral.sh/uv/). For the browser tests install Playwright in the project environment. Set `CHROMIUM` to an installed browser path or install the Playwright browser as shown.

```sh
uv sync --locked
uv pip install playwright==1.62.0
.venv/bin/python -m playwright install chromium
make test-browser PYTHON=.venv/bin/python
make build
```

The wheel, source distribution and self-contained HTML appear in `dist/`. The standalone HTML uses the same scene renderer, styles and UI as the web service.

With ansi **0.11.0** on PATH, run `make test-runtime`. For the installer’s private copy, use

```sh
PATH="$HOME/.local/share/ansi-assistant/ansi-0.11.0:$PATH" make test-runtime
```

The runtime test uses a fresh HOME, a scripted Chat Completions endpoint on loopback, an unavailable default profile and a working custom profile. It starts the released runtime with a shell controller that refuses commands. It checks isolated histories, a follow-up across a restart, pausing the last agent and resuming it.

## Code map

- `src/ansi_assistant/__main__.py` owns the launcher, service lock and lifecycle. `install.py` pins the release and checksums for three host targets.
- `server.py` serves the UI and authenticated API on IPv4 loopback. The browser exchanges the private code for a token stored in the tab’s session storage. The CLI has a separate shutdown key.
- `workspace.py` validates browser input and renders definitions. It checks for external edits, validates proposed live files with `ansi agents --json`, checks each newly enabled or changed profile and restores previous files on reload errors. The server owns live session references and reads completed turns from the journal.
- `runtime.py` invokes the CLI without a shell. It passes messages through stdin, uses a dedicated `ANSI_SESSION_STORE` and starts `ansi runtime serve` for schedules.
- `page.py` assembles `web/` into the served or exported page. The browser test compares the preview to the actual Markdown written by Python.

## Recover a workspace

For an interrupted setup, run the launcher again and unlock the same address. For an unavailable model, start the provider or run `./ansi-assistant login`, then refresh the profile list. Restart Assistant if you changed its environment. A busy port can be changed with `--port`. Service errors go to `web.log` in the data directory.

Edit project definitions in `.ansi/agents/` or personal ones in `~/.ansi/agents/`. The server scans both every two seconds and checks again before accepting a write. `sources.py` resolves precedence and reads files. `markdown.py` handles the supported frontmatter. `workspace.py` reconciles changes and stores fingerprints, approvals and private metadata. The private `workspace/agents/` directory holds the last applied runtime snapshot, including disabled copies of unapproved definitions. Leave that directory untouched. If an interrupted write corrupts the runtime snapshot, stop the service and back up the entire data directory before restoring a matching snapshot and state file.

To inspect the live journal with the matching ansi binary on PATH, run

```sh
data="$HOME/.local/share/ansi-assistant/live"
ansi -C "$data/workspace" --session-store "$data/sessions.sqlite" ls --json
```

Use the session name displayed in Chat with `show NAME --last` in place of `ls --json`. A process crash can leave the detached scheduler running. Use the same workspace and store with `runtime status` or `runtime stop` to inspect or stop it. Do not start another runtime for that store with different shell permissions.

## v0 verification

The original standalone ZIP had SHA-256 `020e723e9777057ede6c311b70ac0bc107de92d8000307ce649eb18697056cd8`. Its six regression cases are in `tests/test_assistant.py`. The app retains the desktop and mobile layouts, pixel art and editable Markdown preview.

| Screen | 1350 px | 390 px |
| --- | --- | --- |
| Create an agent | [Desktop](editor-1350.png) | [Mobile](editor-390.png) |
| Conversation | [Desktop](workspace-1350.png) | [Mobile](workspace-390.png) |

In a Linux x86-64 browser walkthrough, a local Qwen2.5 1.5B Instruct model served by llama.cpp answered the suggested planning request through ansi. After a reload during generation and a full service restart between turns, the model recalled “Marigold.” The scripted walkthrough took about six seconds from launch to the first reply with the runtime installed, profile configured and model already loaded. That excludes installation, sign-in and human reading time. A separate fresh-home test exercised the Linux download, verification and launcher.

This historical walkthrough used the former chat-only mode. A scripted provider also produced one scheduled result that remained single across a restart. Hosted provider sign-in, macOS hardware, VM execution and unaided first-use timing still need independent trials.

Pushing a version tag matching `pyproject.toml` runs the draft release workflow. It builds and checks the packages, then uploads them to a draft without publishing. Compare the platform archive hashes with a local rebuild before publishing, and update the tap only after the release downloads are available.

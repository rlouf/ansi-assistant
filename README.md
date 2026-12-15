# ansi Assistant

A single-user web app for creating and managing [ansi](https://github.com/rlouf/ansi) agents. It opens the installer for an empty workspace. Once you finish setup, the same address opens the workspace directly.

## Start the web app

Unzip the folder and open a terminal there. On a Mac or Linux machine with Python 3.10+ and system time zones, run the launcher.

```sh
./ansi-assistant
```

Open [127.0.0.1:3784](http://127.0.0.1:3784/). You can close the browser and the terminal. Running the command again reports the same address. If your unzip tool removed the executable bit, use `python3 assistant.py` in place of `./ansi-assistant`.

```sh
./ansi-assistant status
./ansi-assistant stop
```

The service stays up until stopped or the machine shuts down. Restart it with the same command after a reboot. To run it under an existing login service manager, use `./ansi-assistant serve` as its foreground command. The launcher leaves login items and shell profiles alone.

## Create agents

1. Choose a starter or **Create your own agent**. Give the agent a name and instructions. The preview shows its filename and Markdown.
2. Select a model profile that exists in your ansi configuration, or keep the workspace default. Decide whether to grant the `calendar` plugin read access and when to run the agent. Schedules use the time zone of the browser that creates them.
3. On **Review setup**, add another agent if you want. Open the workspace to save all definitions together.
4. Switch agents to see their conversations, inspect their files and keep notes. Edit, pause, resume or remove an agent from the same screen. Renaming an existing agent preserves its filename.

The standard preview uses sample replies. It never calls a model or contacts Telegram or your calendar. **Download .md** gives you a real agent definition. Place it under `agents/` in an ansi project and check it with `ansi agents`. Review schedules and permissions before loading a file into a running project. A read grant requires a separately configured plugin called `calendar`. Telegram pairing is illustrated only.

## Use your own runtime

The optional live mode uses your local ansi CLI and its configured model. It is intended for a trusted, single-user Mac or Linux host. The server binds to loopback and has no account system. Keep it private. Do not forward the port or expose it to other users. Model calls may incur charges, run tools and modify files in the assistant workspace.

Check the [ansi prerequisites](https://rlouf.github.io/ansi/reference/quickstart/), configure a provider with `ansi init` and check your setup with `ansi doctor`. Then launch a separate live workspace.

```sh
./ansi-assistant start --live --port 3785
./ansi-assistant status --live --port 3785
```

Open [127.0.0.1:3785](http://127.0.0.1:3785/). Enter the name of an installed model profile with **Another profile** if needed. No credentials go in the web form. Creating an agent writes its definition to the managed workspace and asks ansi to reload. New messages start or resume a named session using the selected agent. After changing its definition, the next turn starts a new session. The web app keeps earlier messages visible. Clear chat starts a fresh conversation. The Notes tab is for personal notes and does not inject them into prompts.

The runtime manages schedules while the host is awake. Its recorded runs are available in the terminal with `ansi ls` in the workspace. The chat tab displays turns submitted through this app. The web app currently accepts one live turn at a time.

```sh
./ansi-assistant stop --live --port 3785
```

Stopping the web service leaves any separate ansi runtime alone. To stop the runtime too, finish active work and run `ansi runtime stop` from the corresponding workspace.

## Storage

Data is under `~/.local/share/ansi-assistant/demo/` for the preview and `~/.local/share/ansi-assistant/live/` for live mode. Each directory contains app state in `state.json`, service metadata and logs, and the managed project in `workspace/`. Edit definitions from the web app. State and conversations are local plaintext. Removing an agent removes its app record and managed file. ansi keeps its own session journal.

Use `--data PATH` for a dedicated custom data directory. Keep the same flags for start, status and stop. Keep demo and live data separate. For a portable offline preview, run `./ansi-assistant export > assistant.html`. This file uses the browser's local storage when available and has no connection to the server.

## Checks

```sh
python3 -m unittest -v
```

The tests use temporary directories and do not call a model. The live chat path has also been checked against ansi 0.10.1 with a scripted local model.

# fluidmeet-live

A live meeting copilot skill for **Claude Code**, **OpenAI Codex** and **Gemini CLI**, packaged as a plugin, a plugin marketplace and a Gemini extension.

It reads live captions from FluidVoice's local HTTP API (`http://127.0.0.1:47733/v1/meetings/live`, FluidVoice v1.6.13+ on macOS) so your agent can:
- Follow live meeting captions incrementally (`304 Not Modified` polling)
- Keep running timestamped notes, decisions, action items and open questions
- Surface context from prior saved FluidMeet meetings or workspace docs
- Answer your questions raised mid-call with short, sourced answers
- Reconcile the live notes against the finalized multi-speaker transcript when the call ends

> Not affiliated with or endorsed by FluidVoice or its authors.

## Prerequisites

1. **FluidVoice v1.6.13+** on macOS with **Settings -> Local API** enabled (default port `47733`).
2. **[`uv`](https://docs.astral.sh/uv/)** (`brew install uv`). It runs the script and fetches a suitable Python (3.10+) if needed; the script has no third-party dependencies.
3. An agent that runs **on the same Mac**: the Local API listens only on `127.0.0.1` and blocks browser and remote access.

## Installation

### Claude Code

```bash
claude plugin marketplace add https://github.com/natefaerber/fluidmeet-live.git
claude plugin install fluidmeet-live@natefaerber-fluidmeet

# or, inside a Claude Code session:
# /plugin marketplace add https://github.com/natefaerber/fluidmeet-live.git
# /plugin install fluidmeet-live@natefaerber-fluidmeet
```

### OpenAI Codex (CLI and ChatGPT desktop)

```bash
codex plugin marketplace add https://github.com/natefaerber/fluidmeet-live.git
# then install "FluidMeet Live" via /plugins in Codex CLI or the Plugins tab in the ChatGPT desktop app
```

Or copy just the skill into `~/.agents/skills/fluidmeet-live`:

```bash
tmp="$(mktemp -d)" \
  && git clone --depth 1 https://github.com/natefaerber/fluidmeet-live.git "$tmp/fluidmeet-live" \
  && mkdir -p ~/.agents/skills \
  && cp -R "$tmp/fluidmeet-live/skills/fluidmeet-live" ~/.agents/skills/ \
  && rm -rf "$tmp"
```

### Gemini CLI

```bash
gemini extensions install https://github.com/natefaerber/fluidmeet-live.git   # extension
gemini skills install https://github.com/natefaerber/fluidmeet-live.git       # or just the skill
```

SSH URLs (`git@github.com:natefaerber/fluidmeet-live.git`) work too if you have GitHub SSH keys set up.

## Using it

Activate `fluidmeet-live` at the start of a meeting; no extra setup prompt is needed. During the call, use short prompts:
- **"Catch me up"** / **"What did I miss?"**
- **"Look up [X]"** / **"Fact check that"**
- **"Status"** / **"Notes so far"**
- **"Capture that"** / **"Add action item [X]"**
- **"Prior context [topic/person]"**
- **"Draft reply"** / **"How should I answer?"**
- **"Wrap up"**: summarize now. The summary also runs on its own when the agent sees the call end, which needs the agent to be following the call (it starts a background `watch` where it can); otherwise it runs on the next poll or when you say "Wrap up".

## Privacy

- The script talks only to FluidVoice on `127.0.0.1`. It refuses any other host and ignores `http_proxy` / `HTTPS_PROXY`, so captions never pass through a proxy.
- **Your agent sends what it reads to its AI provider.** Live captions of everyone on the call, and the saved transcripts it fetches, go to Anthropic, OpenAI or Google as part of your conversation, under that provider's terms. Tell the people on the call if your setting requires it.
- The agent looks things up on its own only for questions from **your microphone** (the `you` channel; in a shared room or on speakerphone, tell it so, and it treats those like everyone else's). Questions from others on the call are offered as a lookup and run only when you say so, and it never puts workspace or meeting contents into web searches.
- The only file the script writes is a small cursor (session ID, revision, caption IDs, or a short hash for captions without one; no caption text) in your per-user temp directory, mode `0600`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Cannot reach FluidVoice Local API` | Open FluidVoice, enable **Settings -> Local API**, check the port. A non-default port: set `FLUIDVOICE_API_PORT` or pass `--port`. |
| `uv: command not found` in a sandbox | The sandbox has a shorter `PATH`. Call `uv` by its full path: run `command -v uv` in your own terminal (common places: `~/.local/bin/uv`, `/opt/homebrew/bin/uv`, `~/.cargo/bin/uv`, `~/.local/share/mise/shims/uv`). |
| `Failed to initialize cache at ~/.cache/uv` in a sandbox | The sandbox can't write uv's cache. Prefix the command with `UV_CACHE_DIR="$TMPDIR/uv-cache"`. |
| Old meeting reported as `ENDED` | Attach with `poll --reset` (the skill does this); it ignores a cursor left from an earlier meeting. |
| `transcript` returns 404 right after a call | FluidMeet is still saving it. Use `--wait 30`, or list `meetings --limit 5` and fetch the matching ID. |
| Captions show `availability=degraded` | FluidVoice's speech recognition is struggling; the reason is printed. Notes continue from what arrives. |

Command details, endpoints and status codes: [`skills/fluidmeet-live/references/local-api.md`](skills/fluidmeet-live/references/local-api.md).

## Development

```bash
uv run --python '>=3.10' python -m unittest discover -s tests -v
```

The tests run the script against a fake FluidVoice API on a random loopback port; no FluidVoice install is needed. See [CHANGELOG.md](CHANGELOG.md) for changes.

## License

[MIT](LICENSE)

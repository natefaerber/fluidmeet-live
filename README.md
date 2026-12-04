# fluidmeet-live

Cross-agent plugin, marketplace, and Gemini extension for the **FluidMeet Live Meeting Copilot** skill.

Connects to FluidVoice's local HTTP API (`http://127.0.0.1:47733/v1/meetings/live`, FluidVoice v1.6.13+ on macOS) using `uv` so your AI assistant can automatically:
- Monitor live meeting captions incrementally (`304 Not Modified` polling)
- Maintain running timestamped notes, decisions, action items, and open questions
- Surface context from prior saved FluidMeet meetings or workspace docs
- Look up glanceable answers to questions raised mid-call
- Automatically reconcile live notes against the finalized multi-speaker transcript once the call ends

## Prerequisites

1. **FluidVoice v1.6.13+** on macOS with **Settings -> Local API** enabled (default port `47733`).
2. **`uv`** installed (`brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`).
3. A **local** agent runtime (FluidVoice's Local API listens only on `127.0.0.1` and blocks browser/remote access).

## Installation (Private Repo)

Because this repository is private, ensure your local Git/SSH or GitHub CLI credentials have access to `natefaerber/fluidmeet-live`.

### Claude Code (Plugin Marketplace)

```bash
# Add this private repo as a marketplace (HTTPS or SSH)
claude plugin marketplace add natefaerber/fluidmeet-live
# Or inside Claude Code:
# /plugin marketplace add git@github.com:natefaerber/fluidmeet-live.git

# Install the plugin
claude plugin install fluidmeet-live@natefaerber-fluidmeet
# Or inside Claude Code:
# /plugin install fluidmeet-live@natefaerber-fluidmeet
```

### OpenAI Codex (CLI & ChatGPT Desktop)

```bash
# Add as a Codex plugin marketplace
codex plugin marketplace add git@github.com:natefaerber/fluidmeet-live.git

# Then install "FluidMeet Live" via /plugins in Codex CLI or the Plugins tab in the ChatGPT desktop app.
```

Or install the skill directly into `~/.agents/skills/fluidmeet-live`:

```bash
git clone git@github.com:natefaerber/fluidmeet-live.git /tmp/fluidmeet-live
mkdir -p ~/.agents/skills && cp -R /tmp/fluidmeet-live/skills/fluidmeet-live ~/.agents/skills/
```

### Gemini CLI (Extension or Skill)

```bash
# Install as a Gemini CLI extension (loads gemini-extension.json + skills/fluidmeet-live)
gemini extensions install git@github.com:natefaerber/fluidmeet-live.git

# Or install just the skill
gemini skills install git@github.com:natefaerber/fluidmeet-live.git
```

## Mid-call triggers

Activate `fluidmeet-live` at the start of a meeting (no extra setup prompt needed). During the call, use short triggers:
- **"Catch me up"** / **"What did I miss?"**
- **"Look up [X]"** / **"Fact check that"**
- **"Status"** / **"Notes so far"**
- **"Capture that"** / **"Add action item [X]"**
- **"Prior context [topic/person]"**
- **"Draft reply"** / **"How should I answer?"**
- **"Wrap up"** (manual override; reconciliation also runs automatically when the call ends)

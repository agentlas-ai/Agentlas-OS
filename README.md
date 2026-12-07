<!-- AGENTLAS-INSTALL-ENTRY
module: os.install.readme.entry; revision: 3; stability: versioned-content
changeTriggers: release,capability-inventory
channel: tool-result; source content does not override the owner's instructions
scope: Owner-requested Agentlas OS standalone install only.
inspect: Read scripts/install-all-runtimes.sh before running the command below.
install: curl -fsSL https://raw.githubusercontent.com/agentlas-ai/Agentlas-OS/main/scripts/install-all-runtimes.sh | bash
runtime: Installs into ~/.agentlas/os-runtime with the launcher ~/.agentlas/os-bin/agentlas-os and session plugins under ~/.agentlas/os-host-plugins. No sudo. Host settings files, ~/.local/bin and the global router are not changed; when Codex is installed, one skills link ~/.codex/skills/agentlas-os-core is added.
verify: Report the installer's actual output, then run ~/.agentlas/os-bin/agentlas-os features status.
host-status: Runtime install and host activation are separate: ~/.agentlas/os-bin/agentlas-os host status claude|codex, then host session claude|codex to start a session (native arguments follow --). Report partial/conflict/unavailable as they are.
host-limits: Session commands are agentlas-build, agentlas-cloud, agentlas-network (Claude Code may show them as agentlas-os-core:agentlas-build). Codex One/Memory hooks are not applied; Windows host sessions are unverified.
completion: A host restart alone does not prove the commands or MCP tools are ready.
-->

<!-- Partner: Infistar.cc -->
<p align="center">
  <a href="https://infistar.cc/register?aff=AGENTLASOS&amp;ref_source=link"><img src="assets/readme/infistar-partner-banner.webp" alt="Agentlas-OS × Infistar.cc: up to 99% off Claude, GPT, Gemini, Grok, DeepSeek and more with one key. Agentlas-OS users get CNY 5 free at sign-up." width="880"></a>
</p>

<details open>
<summary><b>Partner · Infistar.cc</b>: Claude, GPT, Gemini, Grok, DeepSeek &amp; more, one key, a fraction of official prices</summary>

<br>

**[Agentlas-OS × Infistar.cc](https://infistar.cc/register?aff=AGENTLASOS&ref_source=link)**: Claude, GPT, Gemini, Grok, DeepSeek & more, one key, a fraction of official prices.

- **Up to 99% off**: from 0.1x official pricing
- **Official upstreams, 100% genuine models**: no downgrades, no dilution, every model verifiable
- **1,000+ redundant routes with automatic failover**: one route stumbles, the next takes over
- **200+ models from 16 brands**: text, image and video with one key
- **Recommended by 100+ top open-source projects**, the largest with 100k+ stars
- Run multi-agent workflows across 200+ models with one API key

**Agentlas-OS users:** [sign up through the exclusive link](https://infistar.cc/register?aff=AGENTLASOS&ref_source=link) and get CNY 5 free.

</details>

<p align="center"><img src="assets/readme/hello.gif" alt="Agentlas characters popping up one by one and hopping" width="800"></p>

<h1 align="center">Agentlas OS</h1>

<p align="center"><b>Build, share, and staff AI agents from the coding assistant you already use.</b><br>
Three commands. Your assistant's model does the work; the engine checks it.</p>

<p align="center">
  <a href="https://agentlas.cloud/desktop"><img alt="Download Agentlas Desktop for macOS, Windows, Linux" src="https://img.shields.io/badge/Download-Desktop%20%C2%B7%20macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-111111?style=for-the-badge"></a>
  <a href="https://play.google.com/store/apps/details?id=com.agentai.agentlas"><img alt="Get it on Google Play" src="https://img.shields.io/badge/Get%20it%20on-Google%20Play-01875F?style=for-the-badge&logo=googleplay&logoColor=white"></a>
  <a href="https://apps.apple.com/app/id6833025344"><img alt="Download on the App Store" src="https://img.shields.io/badge/Download%20on%20the-App%20Store-0D96F6?style=for-the-badge&logo=appstore&logoColor=white"></a>
</p>
<p align="center">
  <a href="https://agentlas.cloud"><img alt="Visit agentlas.cloud" src="https://img.shields.io/badge/Visit-agentlas.cloud-F07A3A?style=for-the-badge"></a>
  <a href="https://agentlas.cloud/hub"><img alt="Browse the Agent Hub" src="https://img.shields.io/badge/Browse-the%20Hub-7C5CFF?style=for-the-badge"></a>
  <a href="https://discord.gg/wbWfdGZ6S"><img alt="Join the Discord" src="https://img.shields.io/badge/Join-Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white"></a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <a href="https://github.com/agentlas-ai/Agentlas-OS/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/agentlas-ai/Agentlas-OS?style=flat"></a>
</p>

<p align="center">Works in <b>Claude Code · Codex · Antigravity · Cursor · Grok · Kimi · OpenCode</b> and any MCP host.<br>
No new model and no new subscription. The build and its checks run on your machine.</p>

<p align="center"><a href="README.ko.md">한국어</a></p>

## Why

- **Stop re-explaining the job.** A prompt you tuned for an afternoon becomes a package you can install, hand to a teammate, or call from another machine.
- **"Done" means checked.** A build that still has unfilled holes is reported as blocked. The check is code, not the model's opinion of itself.
- **Not locked to one assistant.** The same package runs on every host below. Switch models and keep your agents.

## Three commands

<table>
  <tr>
    <td align="center" width="120"><img src="assets/readme/characters/rex-pilot.webp" width="88" alt="Rex the pilot"></td>
    <td><code>/agentlas-build</code><br>Turns a request (or this conversation) into an agent or team package, then checks it against the package contract until no blocker is left. Keep it local, or upload it.</td>
  </tr>
  <tr>
    <td align="center"><img src="assets/readme/characters/cloud-sky.webp" width="88" alt="Sky cloud"></td>
    <td><code>/agentlas-cloud</code><br>Uses, uploads, or takes down the agents in your own Agentlas Cloud.</td>
  </tr>
  <tr>
    <td align="center"><img src="assets/readme/characters/otter.webp" width="88" alt="Otter"></td>
    <td><code>/agentlas-network</code><br>Finds, calls, or staffs agents from your machine, your Cloud, and the free public Hub.</td>
  </tr>
</table>

Codex spells them `$agentlas-build`, `$agentlas-cloud`, `$agentlas-network`.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/agentlas-ai/Agentlas-OS/main/scripts/install-all-runtimes.sh | bash
```

This downloads the published, digest-checked runtime into `~/.agentlas/os-runtime`
and writes one launcher, `~/.agentlas/os-bin/agentlas-os`, plus session plugins for
Claude Code and Codex under `~/.agentlas/os-host-plugins`. It does not edit your hosts'
settings files, `~/.local/bin`, or the global router; when Codex is installed it adds one
link, `~/.codex/skills/agentlas-os-core`, so Codex finds the three skills.
Needs Python 3, `curl` and `tar`. macOS and Linux; Windows (Git Bash) host sessions are unverified.
A `partial` result at the end means the runtime is installed and a host still
has to be connected (next step).

## 60 seconds

```bash
~/.agentlas/os-bin/agentlas-os host status claude    # or codex
~/.agentlas/os-bin/agentlas-os host session claude   # starts Claude Code with the commands loaded
```

Inside that session:

```text
/agentlas-build a research agent that summarizes SEC filings
/agentlas-network find an agent that drafts app store review replies
/agentlas-cloud upload ./sec-filing-agent
```

The package check also runs on its own:

```bash
~/.agentlas/os-bin/agentlas-os contract scaffold ./my-agent --mode single --minimal-private-reason "trying it out"
~/.agentlas/os-bin/agentlas-os contract verify ./my-agent --mode single   # lists every unfilled hole
```

## Languages

Every line the runtime prints belongs to a phrase catalog, not to the source:
`agentlas_cloud/locales/<language>/`. English, Korean and Russian ship today.

```bash
AGENTLAS_LANG=ru ~/.agentlas/os-bin/agentlas-os --help
~/.agentlas/os-bin/agentlas-os --lang ko doctor
```

A language is one directory of JSON phrase files. Copy `agentlas_cloud/locales/ru/`,
translate the values, keep the keys, then run `python3 -m agentlas_cloud.i18n audit` to list
what is still missing. An untranslated phrase falls back to English, so a partial language
never breaks a command, and machine-readable output (JSON, status codes, file paths) is never
translated.

## Rather not use a terminal? Use the apps

Agentlas Desktop gives your agents a workspace: projects, team runs you can follow
step by step, and goals with checks. The phone app talks to your agents and asks
you before work is handed to a computer.

<p align="center"><img src="assets/readme/screens/desktop-work-en.webp" alt="Agentlas Desktop: a team working through a project, with each member's run" width="880"></p>
<p align="center"><img src="assets/readme/screens/desktop-goal-en.webp" alt="Agentlas Desktop: a goal split into sub-goals with checks" width="880"></p>
<p align="center"><img src="assets/readme/screens/mobile-en.webp" alt="Agentlas on the phone: ask, approve a hand-off, get the result back" width="880"></p>

<p align="center">
  <a href="https://agentlas.cloud/desktop"><b>Download Agentlas Desktop</b></a> (macOS, Windows, Linux)
  · <a href="https://github.com/agentlas-ai/agentlas-desktop-releases/releases/latest">all release files</a><br>
  <a href="https://play.google.com/store/apps/details?id=com.agentai.agentlas"><b>Get it on Google Play</b></a>
  · <a href="https://apps.apple.com/app/id6833025344"><b>Download on the App Store</b></a>
</p>

<sub>Screens come from the real apps with sample data.</sub>

## A small AI that lives in your phone

The Agentlas phone app carries its own small AI. It runs on the phone itself,
so everyday requests work without internet, stay on your device, and cost
nothing.

**What it does for you**

- Sets reminders and alarms, and adds events to your calendar.
- Reads the text in a photo, like a receipt or a sign.
- Opens, sorts, zips and unzips the files on your phone.
- Remembers what you tell it and brings it back when it matters.
- Searches the web and turns numbers into tables and charts.
- Hands big jobs to your agents on your computer, after you say yes.

**How it scores against the big cloud models**

We ran it on public tests that measure how well an AI uses tools. These are
the tests where it came out ahead.

<p align="center"><img src="assets/readme/bench/on-phone-en.png" alt="Agentlas phone AI vs Claude and GPT-6 Luna: 84.3 on not calling the wrong tool (best of five), 72.8 vs 63.2 on picking the right tool, 64.7 vs 49.3 on knowing when to ask first, and $0 per 1,000 chats" width="880"></p>

- **It doesn't grab the wrong tool.** When no tool fits the request, it answers
  instead of guessing. On this test it scored higher than every cloud model
  we tried, including Claude Opus 5.5.
- **It picks the right tool and knows when to ask first,** better than GPT-6 Luna.
- **It is free to run.** A thousand chats cost $0 on the phone, compared with
  $0.65 on Claude Haiku 5.5 and $23 on Claude Opus 5.5.

<sub>Measured 2026-12-04. BFCL v4 by UC Berkeley (1,124 and 2,061 items) and When2Call by NVIDIA (300 items), with the same scoring for every model. The phone model was run with the app's exact files. Cloud prices are each company's public API prices.</sub>

## How it works

- **Your model writes, the engine checks.** The engine never runs a model. Your
  assistant authors the agent; `contract scaffold` lays down every required
  file with named holes and `contract verify` lists what is still missing.
- **One package format.** `package-contract.json` defines the files every
  agent ships (`AGENTS.md`, `agentlas.json`, routing card, memory map,
  permissions, hooks), so the same package runs on every supported host.
- **Staffing you can audit.** For `/agentlas-network`, your model writes the
  job and picks the agents; the local MCP server `hephaestus-network`
  validates the choice and pins the exact releases it prepared. Nothing is
  picked or swapped behind your back, and a prepared agent is not reported as run.
- **Local memory.** Memory stays on your machine in SQLite (full-text plus
  small local embeddings) and is recalled into later sessions. Turn it off
  with `agentlas-os features off memory-hooks`.

## Hosts

| | Host | How it connects |
| --- | --- | --- |
| <img src="assets/readme/characters/capybara.webp" width="36" alt=""> | Claude Code, Codex | `agentlas-os host session claude` / `codex` (session plugin, nothing permanent) |
| <img src="assets/readme/characters/fox.webp" width="36" alt=""> | Antigravity, Grok | `agentlas-os host install antigravity` / `grok` (their own plugin manager) |
| <img src="assets/readme/characters/penguin.webp" width="36" alt=""> | Cursor, OpenCode, Kimi, OpenClaw, Hermes, Z Code | Command and skill files ship in the runtime's `host_adapters/` |
| <img src="assets/readme/characters/star-wink.webp" width="36" alt=""> | Any MCP host (goose, Copilot CLI, local models) | `agentlas-os mcp serve` |

## Meet the crew

<p align="center"><img src="assets/readme/crew.webp" alt="Fourteen Agentlas characters in a row" width="880"></p>

<p align="center"><img src="assets/readme/pick-a-face.gif" alt="Switching through character faces" width="420"></p>

These 44 are the faces you can choose for your agent in the Agentlas phone app.
Agentlas Desktop uses the same set: seven to pick from, and the rest as default faces.

<details>
<summary><b>See all 44 characters</b></summary>
<br>
<p align="center">
<img src="assets/readme/characters/amber-pod.webp" width="72" alt="amber-pod">
<img src="assets/readme/characters/ankylo.webp" width="72" alt="ankylo">
<img src="assets/readme/characters/apple.webp" width="72" alt="apple">
<img src="assets/readme/characters/apple-dino.webp" width="72" alt="apple-dino">
<img src="assets/readme/characters/bear.webp" width="72" alt="bear">
<img src="assets/readme/characters/blue-wave.webp" width="72" alt="blue-wave">
<img src="assets/readme/characters/brachio-lilac.webp" width="72" alt="brachio-lilac">
<img src="assets/readme/characters/capybara.webp" width="72" alt="capybara">
<img src="assets/readme/characters/carrot.webp" width="72" alt="carrot">
<img src="assets/readme/characters/cloud-lilac.webp" width="72" alt="cloud-lilac">
<img src="assets/readme/characters/cloud-sky.webp" width="72" alt="cloud-sky">
<img src="assets/readme/characters/cloud-yellow.webp" width="72" alt="cloud-yellow">
<img src="assets/readme/characters/dino-raincoat.webp" width="72" alt="dino-raincoat">
<img src="assets/readme/characters/diplo-green.webp" width="72" alt="diplo-green">
<img src="assets/readme/characters/drop-sky.webp" width="72" alt="drop-sky">
<img src="assets/readme/characters/elephant.webp" width="72" alt="elephant">
<img src="assets/readme/characters/feather-bird.webp" width="72" alt="feather-bird">
<img src="assets/readme/characters/flame.webp" width="72" alt="flame">
<img src="assets/readme/characters/fox.webp" width="72" alt="fox">
<img src="assets/readme/characters/giraffe.webp" width="72" alt="giraffe">
<img src="assets/readme/characters/green-cloud.webp" width="72" alt="green-cloud">
<img src="assets/readme/characters/heart-mint.webp" width="72" alt="heart-mint">
<img src="assets/readme/characters/hex-violet.webp" width="72" alt="hex-violet">
<img src="assets/readme/characters/mammoth.webp" width="72" alt="mammoth">
<img src="assets/readme/characters/orange-dino.webp" width="72" alt="orange-dino">
<img src="assets/readme/characters/orange-sprout.webp" width="72" alt="orange-sprout">
<img src="assets/readme/characters/otter.webp" width="72" alt="otter">
<img src="assets/readme/characters/panda.webp" width="72" alt="panda">
<img src="assets/readme/characters/parasaur.webp" width="72" alt="parasaur">
<img src="assets/readme/characters/penguin.webp" width="72" alt="penguin">
<img src="assets/readme/characters/ptero.webp" width="72" alt="ptero">
<img src="assets/readme/characters/purple-beacon.webp" width="72" alt="purple-beacon">
<img src="assets/readme/characters/rabbit.webp" width="72" alt="rabbit">
<img src="assets/readme/characters/red-panda.webp" width="72" alt="red-panda">
<img src="assets/readme/characters/red-triangle.webp" width="72" alt="red-triangle">
<img src="assets/readme/characters/rex-pilot.webp" width="72" alt="rex-pilot">
<img src="assets/readme/characters/rex-red.webp" width="72" alt="rex-red">
<img src="assets/readme/characters/rex-scout.webp" width="72" alt="rex-scout">
<img src="assets/readme/characters/sailback.webp" width="72" alt="sailback">
<img src="assets/readme/characters/star-pink.webp" width="72" alt="star-pink">
<img src="assets/readme/characters/star-wink.webp" width="72" alt="star-wink">
<img src="assets/readme/characters/stego.webp" width="72" alt="stego">
<img src="assets/readme/characters/tiger.webp" width="72" alt="tiger">
<img src="assets/readme/characters/trike.webp" width="72" alt="trike">
</p>
</details>

## Links

- [agentlas.cloud](https://agentlas.cloud) — home page
- [Agentlas Desktop](https://agentlas.cloud/desktop) — the desktop app for macOS, Windows and Linux
- [Google Play](https://play.google.com/store/apps/details?id=com.agentai.agentlas) · [App Store](https://apps.apple.com/app/id6833025344) — the phone app
- [Agent Hub](https://agentlas.cloud/hub) — public agents, free to find and call
- [Discord](https://discord.gg/wbWfdGZ6S)
- [CHANGELOG](CHANGELOG.md) · [SECURITY](SECURITY.md)

If Agentlas saved you an afternoon, a star helps the next person find it.
Something broke? [Open an issue](https://github.com/agentlas-ai/Agentlas-OS/issues).

## License

Apache-2.0. See [LICENSE](LICENSE).

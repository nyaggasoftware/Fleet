<p align="center"><img src="assets/banner.svg" alt="Fleet: your projects improve while you sleep. Idea, Claude, tests, Codex, shipped." width="100%"></p>

<p align="center">
  <a href="https://discord.gg/UNJMurVbty"><img src="https://img.shields.io/badge/Discord-Join%20us-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Join our Discord"></a>
  <a href="https://github.com/nyaggasoftware/Fleet/actions/workflows/checks.yml"><img src="https://img.shields.io/github/actions/workflow/status/nyaggasoftware/Fleet/checks.yml?branch=main&style=for-the-badge&label=tests" alt="Test status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-5cc8a1?style=for-the-badge" alt="MIT licence"></a>
  <img src="https://img.shields.io/badge/Arch%20Linux-preview-1793D1?style=for-the-badge&logo=archlinux&logoColor=white" alt="Preview for Arch Linux">
</p>

<p align="center"><a href="#try-it-in-a-minute">Try it</a> · <a href="#what-it-does">What it does</a> · <a href="#set-it-up">Set it up</a> · <a href="FleetDuo3/README.md">Full guide</a> · <a href="https://discord.gg/UNJMurVbty">Discord</a></p>

<p align="center"><a href="https://discord.gg/UNJMurVbty"><img src="https://img.shields.io/badge/%F0%9F%8E%81%20Giveaway%20at%2050%20members-Join%20the%20Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Giveaway at 50 members: join the Discord"></a></p>

<p align="center"><b>We're building a community from the ground up, and you'd be one of the first in.</b><br>At 50 members we draw 3 winners. It's free: join and send one message. <a href="#join-the-community">Prizes and rules</a></p>

Fleet works through your code projects on its own. Claude or DeepSeek writes a small change, your tests run in a sandbox with no network, and Codex decides whether it ships. You add projects, then read what changed.

<p align="center"><img src="assets/dashboard.svg" alt="The Fleet dashboard with made-up projects, showing each job and its stage" width="85%"></p>

## Try it in a minute

No sign-in and no AI calls. This shows the dashboard with made-up projects:

    git clone https://github.com/nyaggasoftware/Fleet && cd Fleet/FleetDuo3
    python3 demo.py

## What it does

- Works through your tasks, GitHub issues labelled `fleetduo`, and improvements it finds itself. Use `add --tasks-only` to turn that last part off for a project.
- Commits approved changes to local projects. For GitHub projects it opens a PR and merges it once GitHub reports it clean.
- Lets you choose a GitHub account for each agent.
- Helps on projects other people maintain, through a branch, a fork or a saved patch, and never merges there.
- Saves a tested change if Codex runs out, and retries the review every hour for up to eight days.
- Can use DeepSeek for web research, scoped implementation with `--implement`, code drafts and memory, with Gemini checking the drafts, per project. [Both are off by default.](FleetDuo3/README.md#optional-research-code-drafts-and-project-memory)

## Before you use it

> [!WARNING]
> **Fleet ships by itself.** By default it commits to local projects and merges its own GitHub PRs once Codex approves. Run `python3 fleet.py set auto off` first if you want to approve each change.

- It is an early preview, built and used on Arch Linux. Start with a throwaway project.
- It uses your own Claude and Codex logins and sets no limit on their use. Pay-per-use logins keep billing until you stop it or set a limit.
- Your code goes to Anthropic and OpenAI. Optional extras can send parts of it to other AI providers. Only add projects you are allowed to share.
- Your tests are the safety net. With weak tests, only Codex stands between a bad change and your project.

## Set it up

On Arch, as a normal user:

    sudo pacman -S --needed python git bubblewrap github-cli nodejs npm
    sudo npm install -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code @openai/codex
    git clone https://github.com/nyaggasoftware/Fleet && cd Fleet/FleetDuo3
    bash preflight.sh        # checks tools, logins and isolation

Then follow the [full guide](FleetDuo3/README.md) to add a project and run Fleet in the background.

## Join the community

The [N.Y.A.G.G.A DEN](https://discord.gg/UNJMurVbty) is a small, new Discord server for people who build things and play games. Come and say hi, show what Fleet built for you, ask for help, or find people to play with. **Bring a friend too:** every real person gets us closer to the draw.

**🎁 Giveaway at 50 members**

- 🥇 A Wynncraft rank upgrade. Don't play Wynncraft? Pick something else with the host.
- 🥈 20 Wynncraft crates
- 🥉 10 Wynncraft crates

To enter, send one message in any channel. You need to still be in the server at the draw, with a Discord account older than 30 days. Everyone who enters has the same chance. Bots don't count towards the 50. The giveaway is run by the server's owner, not by GitHub, Discord or Wynncraft.

## Help with Fleet

- **Bugs:** open an issue with the command, its output and your system. Remove keys and private code first.
- **Security problems:** please don't post them in public. Use **Report a vulnerability** on the Security tab.
- **Code:** send one small PR at a time, with a test.

## Working on Fleet itself

[AGENTS.md](AGENTS.md) holds the rules and the next tasks. Changes go through small PRs, reviewed by Codex (comment `@codex review`) and merged once checks pass and findings are resolved.

For a second opinion from Gemini and DeepSeek, open Actions, choose **Fleet advisory review**, run it on `main` and enter the PR number. It sends the changed text to both providers, may cost money, and posts their advice on the PR.

- Only the repository owner can start it. It makes at most one request per provider and never runs the PR's code.
- It takes open PRs to `main` from this repository, with up to 100 changed files of type `.py`, `.sh`, `.md`, `.yml` or `.yaml`, and 60 KB in total.
- Keys are the Actions secrets `GEMINI_API_KEY` and `DEEPSEEK_API_KEY`. Never put keys in files or comments.
- The default models are `gemini-4-neon` and `deepseek-flash`. The Actions variables `GEMINI_MODEL` and `DEEPSEEK_MODEL` change them. Google gives free-tier keys no Neon quota, so Neon fails with error 429 until the key has billing.
- If one provider fails, the run is marked failed but the other review is still posted.

Other workflows can read the repository secrets, so never let people you do not trust push branches here. Review changes to workflows and `tools/review.py` with care.

## Tests

    python3 tools/test_review.py
    python3 FleetDuo3/tests/test_studio.py
    python3 FleetDuo3/tests/test_all.py          # needs bubblewrap

All 86 integration tests pass on Ubuntu with Bubblewrap 0.9.0, using stand-ins for Claude, Codex and GitHub. Each PR also runs the full preflight in an Arch container with the real CLIs and placeholder logins. Details are in [VALIDATION.md](FleetDuo3/VALIDATION.md).

<p align="center"><a href="https://discord.gg/UNJMurVbty"><img src="https://img.shields.io/badge/%F0%9F%8E%81%20Giveaway%20at%2050%20members-Join%20the%20Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Giveaway at 50 members: join the Discord"></a></p>

<p align="center"><sub>MIT licence. Fleet is an independent project and is not affiliated with Anthropic, OpenAI, Google or DeepSeek.</sub></p>

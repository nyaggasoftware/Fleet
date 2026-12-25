# FleetDuo 3 • Arch preview

Each project you add finds its own improvements, and you can queue tasks too. Claude or DeepSeek edits, code enforces the rules, your tests run on a clean checkout, Codex reviews. By default it runs nonstop and ships what Codex approves: local projects get a commit, GitHub projects get a PR that is merged once GitHub reports it clean. `set auto pr` stops at the PR. `set auto off` waits for you to accept each exact commit.

Your code, the task text and failing test output are sent to Anthropic. The code and the patch are sent to OpenAI. `add` needs `--ai-ok` to confirm you may do that.

## Optional research, code drafts and project memory

These settings apply to the installed Arch worker, independently of GitHub Actions. Each project starts with both extra providers off. Enabling them permits the data transfers described below. All agents assigned to that project share these settings and its cache. Only enable providers authorized for that project.

Set GEMINI_API_KEY and DEEPSEEK_API_KEY in the worker environment. For systemd, create a private file outside any repository at ~/.config/fleetduo/providers.env (mode 0600). Put one KEY=value per line. Add the following override with `systemctl --user edit fleetduo3.service` for your Fleet service and restart the service when idle.

    [Service]
    EnvironmentFile=%h/.config/fleetduo/providers.env

From FleetDuo3, replace the example project name and paths with your own. Start with publication off if you want to inspect the results first.

    python3 fleet.py set auto off
    python3 fleet.py intelligence clips --topic "How can video editors reduce time to first preview?" --source src/preview.py --source tests/test_preview.py --requests 12
    python3 fleet.py intelligence clips
    python3 fleet.py usage
    python3 fleet.py intelligence clips --off

Each configuration replaces the previous one. Topics set before research moved to DeepSeek stay paused until you run `--topic` again. Use only `--topic` for web research or only `--source` for code drafts. Add `--check` to let Gemini look for faults in each draft before Claude sees it. The status command shows recent attempts and cached content, which can contain private code. Disabling clears this project's cache. It cannot recall data already sent.

* For research, DeepSeek receives only your public question and a fixed instruction, on discovery jobs, and searches the web itself. Fleet accepts only responses with HTTPS citation metadata and reuses them for seven days. Check sources before treating suggestions as evidence. No repository data is added to the search query.
* DeepSeek receives the task brief, selected recent notes and outcomes, research if available, and parts of the tracked source files you listed. List up to 60 files or folders (`--source src/`). A folder shares every source file in it, now and later. For each task Fleet picks the most relevant ones: whole files where they fit, otherwise the lines around the best match, up to 24,000 characters per file and 60,000 in all. It also receives the titles of this project's other unfinished Fleet changes, so that it leaves them alone, but no titles of other people's pull requests. Nothing outside your list is sent, except what a task, a title, an earlier outcome or a Codex reason quotes. Credential detection is best effort. Never select sensitive files or put secrets into tasks.
* With `--source` alone, Claude still evaluates DeepSeek drafts. Add `--implement` to let DeepSeek write changes directly in the isolated copy, also while other agents work on the project. Each edit must match exactly one place in the excerpts it was given. An edit that does not fit together with a change another agent has already saved goes to Claude. If two agents finish at the same moment, both changes are kept, the first one ships and the other is redone on top of it.
* Fleet rates each task as routine, moderate or complex from its wording, length and earlier failures. Complex work always goes to Claude. For the rest, the model furthest below its target writes. The targets cover the latest 100 jobs and are soft: `set share_flash 50` and `set share_pro 10` are the defaults, and Claude gets what is left. `status` shows targets and actual shares. `set deepseek_flash_model` and `set deepseek_pro_model` choose the two models. DEEPSEEK_MODEL only applies to drafts, research and memory.
* A failed test or a Codex revision request goes back to the same editor once, also when Codex was away and answers later, then to the next stronger model, and then the job stops. DeepSeek gets Codex's reasons but never raw test output, because that can quote files you did not share. Invalid edits, outages and a correction that only undoes the edit also move up, and a model that takes over this way may be the last to try. A change gets at most three edits. Changes that a person requests on the PR go to Claude. A Codex HOLD stops publication. Policy, tests, review and publication settings apply to every editor.
* Use `--check-research` with `--topic` to ask Gemini to critique public findings without sending code. It receives the public topic and cited findings only. The separate `--check` option shares drafts and excerpts with Google. An unavailable Gemini check does not block Codex review.
* Show the actual editor and escalation reason with `python3 fleet.py show JOB`. Example configuration (replace the paths and repeat any options you want to keep):

      python3 fleet.py intelligence clips --source src/preview.py --source tests/test_preview.py --implement --topic "How do editors preview short videos?" --check-research --requests 12

* After each group of eight completed outcomes, DeepSeek summarizes up to 40 past outcomes with job IDs. Summaries expire after 30 days. The original job records remain in SQLite. Other projects receive none of this context.
* The extra providers share a per-project rolling 24-hour request cap (default 12). This counts attempts, including failed calls, independently of max_calls_day. It is not a dollar cap. A 401, 403 or 429 pauses that provider across the fleet for an hour. Missing keys, exhausted quotas, missing citations and API errors leave the ordinary Claude and Codex pipeline available. Neither CLI needs the extra keys.
* With `--check`, Gemini receives the task brief, the same excerpts and DeepSeek's draft. It never sees your other files. Google may use content sent with a free-tier key to improve its products, so leave this off for code you must keep private.
* Model overrides are GEMINI_MODEL (default gemini-helium) and DEEPSEEK_MODEL (default deepseek-flash). Web research needs deepseek-flash. Verify access on your accounts. Results are untrusted suggestions. Live API operation and token savings require a pilot.

## Try the interface without signing in
From the FleetDuo3 folder run `python3 demo.py` or `python3 demo.py --once`. This fixture uses 20 synthetic projects in a temporary database. Use arrows or j/k and q. A terminal of 105 columns by 30 rows works well.

## Set up (Arch, as a normal user)

    sudo pacman -S --needed python git bubblewrap github-cli nodejs npm
    sudo npm install -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code @openai/codex
    bash preflight.sh

`doctor` prints the exact sign-in command for each AI tool. FleetDuo uses its own Claude and Codex logins, separate from your everyday ones, to reduce interference from personal settings. Claude Code 2.1.248+ and Codex CLI 0.179.0+ are required.

### Send Claude through a proxy

Fleet can send its Claude calls to a proxy that speaks the Anthropic API, such as [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI), instead of using its own Claude login. Put one of the proxy's API keys in a private file, then give Fleet the address:

    (umask 077; cat > ~/.local/state/fleetduo3/claude/gateway-key)      # paste the key, then Enter and Ctrl+D
    python3 fleet.py set claude_base_url http://127.0.0.1:8317
    python3 fleet.py doctor
    python3 fleet.py set claude_base_url ''                              # back to Fleet's own login

The address must use https unless the proxy runs on this computer. The proxy sees every prompt and the code Claude reads. Codex still uses its own login. Check that the way your proxy gets its access is allowed by your provider's terms.

If tests fail only because of your setup, fix it and run `retry TASK` to test the same commit again.

npm 12 skips install scripts by default, and Claude Code does not start without its own, hence `--allow-scripts`. Use a fresh state directory and a normal account with at least 5 GiB free. Do not reuse an older FLEET_HOME. The preflight stops on failure. Complete separate logins using doctor’s printed commands and rerun it. The minimum version checks are inherited from v2 and are not a promise of compatibility. If bubblewrap fails, resolve that first. Never bypass isolation to run real jobs.

## Run a product loop
Use a disposable, already committed Git project with meaningful offline tests. Substitute your path and test command. Run these from the FleetDuo3 folder. Approved changes are committed to the project unless you run `python3 fleet.py set auto off` first.

    python3 fleet.py add clips --path ~/code/clips --test 'python3 -m unittest discover' --ai-ok
    python3 fleet.py loop clips 'Help a first-time CS2 player find and preview their best moment'      # optional goal
    python3 fleet.py note clips feedback 'Example only: first-time users cannot find preview. Verify this.'
    python3 fleet.py run        # nonstop, or `tick` for one pass
    python3 fleet.py brain      # in another terminal

Without a goal, Claude works out from the README and code who the project is for and what they need. Use `add --tasks-only` for a project that should only do your tasks and labelled issues. Projects you add with `--helper` start no work of their own unless you run `loop` on them.

`run` keeps the loop alive. Each due cycle rotates through user perspectives, evidence and creative ideas, then seeks a small regression-tested change. One of them is a designer that works on the interface, README visuals and SVG logos. A new cycle starts as soon as the last one ends. Use `--hours 6` to space them out. With `auto off`, each project waits for you when a proposal is ready. Commands in another terminal:

    python3 fleet.py tasks
    python3 fleet.py show 1
    python3 fleet.py reject 1 'Already covered in onboarding'
    python3 fleet.py loop clips --off

Use actual IDs. `reject` works on a change that is still waiting. With `auto off`, export a good patch and apply it yourself to the displayed base. Export does not change the source repository. `loop --off` cancels queued discovery tasks but does not terminate running work. Use stop to interrupt. Manual and labelled issue tasks take priority. A failing baseline blocks new work on that commit. The latest four notes and up to eight outcomes are used within a fixed prompt length. Note kinds are feedback, research, idea and metric. They can be sent to both providers. Do not paste secrets.

Research prompts draw on [headline simplicity](https://pubmed.ncbi.nlm.nih.gov/38838159/) and [curiosity gaps](https://pubmed.ncbi.nlm.nih.gov/39762307/). These studies concern news headlines. Test product-specific claims separately. Record real outcomes via note. No automatic web scraping or analytics collection.

## Try it on one repository

With `auto off`, nothing changes in your project until you apply the patch:

    python3 fleet.py set auto off
    python3 fleet.py add demo --path ~/code/demo --test "python3 -m unittest" --ai-ok --tasks-only
    python3 fleet.py task demo "parse_date accepts month 13. Reject it and add a test."
    python3 fleet.py tick
    python3 fleet.py status
    python3 fleet.py show 1
    python3 fleet.py export 1 COMMIT_SHOWN fix.patch      # or: reject 1 "reason"
    python3 fleet.py set auto merge                      # back to shipping by itself

Tests have no network and no home folder. Share dependencies read-only, for example `--ro ~/code/demo/node_modules:node_modules` or `--ro ~/.cargo/registry`. Tools outside `/usr` need `--ro` and a full path in the test command.

## GitHub

    gh auth login --hostname github.com
    python3 fleet.py set login YOUR_LOGIN
    python3 fleet.py add site --github you/site --test "npm test" --ai-ok
    python3 fleet.py approve 2 COMMIT_SHOWN               # only with `auto off`: pushes one branch, opens one draft PR

Open issues labelled `fleetduo` become tasks. Their text is frozen when first seen. **Pushing a branch can start CI with that repository's secrets, and by default Fleet pushes as soon as Codex approves. To read every patch first, use `set auto off`, which covers all projects.**

### Use several GitHub accounts

Run `gh auth login` once for each account. `gh` keeps them all signed in. Then choose who each agent works as:

    python3 fleet.py account NAME               # show the agents and your accounts
    python3 fleet.py account NAME 2             # pick an account for agent 2 from a list
    python3 fleet.py account NAME 3 friend --fork
    python3 fleet.py account NAME 2 --off       # share the account of agent 1 again

Agent 1 has the project's main account, which reads issues and merges. It is `login` unless you give `add --login ACCOUNT`. Another agent commits, pushes and opens PRs as its own account, with the access that account has: a branch, a fork if you give `--fork`, or a saved patch. A job keeps its account to the end, and Fleet never switches the account that `gh` uses elsewhere. If another agent's account stops working, that agent waits and the rest carry on. If the main account stops working, the whole project waits, because Fleet can no longer see its issues or merge.

All accounts share your Claude and Codex logins, and this Linux user can read every GitHub login. Use a separate Linux user where an employer requires that.

With `auto merge`, a PR is merged at that exact commit only when GitHub calls it `clean`: no conflict and no failing or pending check. A repository without CI has only your test command and Codex as gates, so add CI or branch protection where that matters. A PR that is not clean stays open and that project waits for you. If the target branch moves before the merge, the PR is closed and the change is put on the new base, tested and reviewed again. After a few attempts it is left for you.

If a publish is interrupted, inspect the branch and run `python3 fleet.py reconcile JOB FULL_SHA`. It checks GitHub for an existing PR or returns the job to awaiting if neither branch nor PR exists. If only the matching branch exists, re-run approve after inspection. No automatic deletion of remote work. A changed base or removed label may require manual cleanup.

## Help on a project someone else maintains

    python3 fleet.py add theirs --github owner/repo --test "npm test" --ai-ok --helper --fork
    python3 fleet.py task theirs "Fix the rendering bug on the results page and add a test."

Only add projects whose owner lets you send the code to Anthropic and OpenAI. A helper uses your own login and never merges. Fleet checks your access again before every write:

- With push access it opens a PR from a branch.
- Without it, `--fork` allows a fork in your account and a PR from there. A private project is only ever pushed to a private fork.
- Otherwise it saves the patch under `~/.local/state/fleetduo3/handoff` for you to pass on. It sends nothing itself.

Helpers leave issues labelled `fleetduo` to the maintainer, and see the titles of open PRs so they do not repeat that work. Use `add --login ACCOUNT` or `account` to help from another GitHub account.

If someone with write access requests changes on a Fleet PR, Fleet closes it, revises the change with that feedback and opens a new PR, a few times at most. An account without push access cannot look up who has write access, so there Fleet listens to any owner, member or collaborator.

## Run unattended

    python3 fleet.py units
    systemctl --user daemon-reload
    systemctl --user enable --now fleetduo3.service
    loginctl enable-linger "$USER"               # keep running after logout
    systemctl --user status fleetduo3.service
    journalctl --user -fu fleetduo3.service      # follow the log

The service runs nonstop and restarts itself. Fleet starts only as many agents as there is work for: up to 30 at once, and up to three of them on one project. Turn on low effort mode for at most 8, or lower `jobs_per_tick` if the machine runs short of memory or a login hits its rate limit. A pass ends when its slowest job does. With nothing to do it checks again every five minutes.

Every project gets one agent before any project gets a second. Agents on the same project take different tasks, work in separate copies and are told what the others are doing. Changes land one at a time. When one lands, the others are put on the new version, tested and reviewed again, without a new Claude edit unless they conflict. On GitHub, `auto merge` keeps one Fleet PR open per project. A task you queued that needs another agent's unfinished work waits half an hour and tries again. Use `set agents_per_project 1` if tasks must run strictly in order.

There is no limit on AI use. Fleet keeps going until your provider plan refuses, or keeps billing you if you pay per use. Discovery also keeps running on a project that has nothing left to improve, so use `loop NAME GOAL --hours 6` to slow it down. Still in place: one correction round per job, three attempts after errors and a 30-minute timeout per call. A task that fails is retried after three and six more hours, so a plan limit that resets within that time does not lose it.

If Codex cannot run, for example because its plan ran out, the tested change is saved as `unreviewed` and only the review is retried, every hour for up to eight days. Nothing ships without a review. With `set backup_review on`, a separate read-only Claude session reviews changes that only DeepSeek wrote while Codex is away, and its approval ships them like Codex's would. Changes Claude worked on still wait for Codex. Codex is tried first every time, and the PR names the actual reviewer. This uses more of your Claude plan. It is off by default. Each saved change occupies one of the project's agents, so Claude is not spent on ever more work that cannot be reviewed. If the target branch moved, the change is put on the new version and tested again. `reject JOB "why"` drops a saved change.

    python3 fleet.py stop      # kill the current job and pause
    python3 fleet.py resume
    python3 fleet.py usage     # CLI starts, estimated tokens and outcomes
    python3 fleet.py set max_calls_day 100     # optional limit, 0 removes it
    python3 fleet.py set max_usd_call 2        # optional limit per Claude call
    python3 fleet.py set low_effort on         # at most 8 agents from the next pass, off by default
    python3 fleet.py set jobs_per_tick 20      # change the normal maximum
    python3 fleet.py set agents_per_project 5  # more agents on one project
    python3 fleet.py set tests_at_once 3       # with many agents and heavy tests, the others wait their turn, 0 means no limit
    python3 fleet.py set auto off              # ship nothing without me

Claude edits with Opus and Codex reviews, both at medium effort. Change with `set claude_model`, `set claude_effort` or `set codex_effort`.

## Roll back

    systemctl --user disable --now fleetduo3.service
    python3 fleet.py stop
    # Preserve ~/.local/state/fleetduo3 until all drafts and exports are resolved.

Revoke the AI logins and the `gh` login as well. The old FleetDuo state is never read or changed.

## Limits

- Bubblewrap shares the host kernel. For confidential or hostile code, also use a VM.
- The model sandboxes have network access, because the CLIs need it. Each contains only that CLI's own login. The test sandbox has neither.
- A project with a symlink that leads outside itself is refused before any model call.
- Changes to CI, agent instructions, dependency manifests, lockfiles and dotfiles are always held for you to do by hand.
- `CLAUDE.md` is deliberately not given to Claude. Put needed conventions in the task. Codex does see `AGENTS.md`, from the original commit.
- Git LFS, submodules and GitHub Enterprise Server are not supported.
- Run `python3 fleet.py brain` to monitor running jobs. Progress is a stage estimate. `r` retries the selected task and `R` retries every task waiting out a delay, for example after a plan limit resets. `R` leaves held tasks alone. `u` opens a live usage box: Claude use over the last five hours, per project, next to what was used before you last hit a five-hour limit. It is an estimate from Fleet's own calls.

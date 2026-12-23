# Validation • preview
## Update, 2026-12-22
Ubuntu cloud container, Python 3.13.18, bubblewrap 0.9.0 with working namespaces. All 86 integration, 12 Studio and 9 review-tool tests passed. The sandbox failures recorded below did not reproduce, so they came from the original build host. Model CLIs and the GitHub API are still fakes in these tests. On 2026-12-23 the owner ran one local task on a real Arch laptop with real Claude and Codex logins: edited, tested in the sandbox, approved by Codex and left waiting with `auto off`. Real GitHub projects, live auto-merge, parallel sessions on one login and the service remain unverified.

Real Claude Code 2.1.356 was run in Fleet's sandbox against a scripted fake API with a planted login. It could not read or write the login folder directly, through links, by search, or through `@` mentions in the task or CLAUDE.md. Fleet also refuses projects with such links itself. `doctor` passed with real Claude Code and Codex 0.179.0 and placeholder login files.

## Original build host
Build host: Debian 13, Python 3.12.16, git 2.56.1, bubblewrap 0.12.0. No Arch machine, real provider accounts, live GitHub or active timer tested. Do not enable unattended operation until your target passes preflight and a disposable pilot.

The inherited suite returned the same pass/fail/error pattern before and after the changes. 14 passed, 18 failed and 6 errored out of 38. This environment denies bubblewrap NETLINK_ROUTE setup, including a standalone namespace probe. A number of follow-on tests observe missing jobs or logs. The sandbox-dependent paths remain unverified; the environment failure does not establish the absence of other bugs. See the full transcript in tests/integration.log.

The seven new tests use real SQLite and local Git where applicable, with fake sandbox and model results. They passed. Demo navigation and quit were exercised in a pseudo-terminal. No sandbox bypass is included in the application.

## Product tests
```
test_event_accounting (__main__.Product.test_event_accounting) ... ok
test_lenses_and_history (__main__.Product.test_lenses_and_history) ... ok
test_patch (__main__.Product.test_patch) ... ok
test_publishing_lock (__main__.Product.test_publishing_lock) ... ok
test_queued_tasks_first (__main__.Product.test_queued_tasks_first) ... ok
test_rollback (__main__.Product.test_rollback) ... ok
test_twenty (__main__.Product.test_twenty) ... ok

----------------------------------------------------------------------
Ran 7 tests in 6.542s

OK
```

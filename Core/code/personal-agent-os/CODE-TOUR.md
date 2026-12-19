# Core source code tour (learning entry)

This page is a **code map**, not another operating guide. Its only job is to
help a reader follow the actual program. The canonical Agent work instructions
remain in the System Project-Template AGENTS public block.

## Following one task

`paos_context.read_context` selects the current task and named originals.
A normal request uses navigation links. Startup, resume and compact retain
Home rules. A named Markdown section includes its descendants and requires
one matching heading.

`paos_todo.update_task` handles plan, focus and presentation changes.
`_patch_tasks` keeps unedited rows and the original Markdown above the
first tool field. The stage artifact and the ongoing presentation link
have separate lifetimes. `paos_task_links.summary` projects both by Home
and Task ID. No board process is required.

`ContentWatcher.step` passes file events to `MintRunner.changed`. A Home
edit refreshes its document, while subscriptions and the cached dependency
graph survive. A new directory subscription, overflow or reconnect requires
a fresh scan. Before sending, Mint checks live eligibility and the receipt.

## Recipient input storage

`paos_inbox.py` reads the Home selector and owns stored communication facts.
The original source names remain stable CLI and TODO locators. Use
`mail read` or `attention source-status` to resolve them. For an opted-in Home
one SQLite store under installation Data replaces vault input files.
`paos_mail.py` still owns delivery identity and immutable body checks.
`paos_notice.py` projects independent receipt facts. The original dispatch,
native reminder ledger and each owner's TODO keep their existing writers.

`paos_workstation.py` uses `paos_inbox_migrate.prepare_new` before publishing
a new recipient. The selector resolves against the final Home, not its staging path.
Existing Homes keep their storage until an explicit offline migration.
Use check, apply and rollback with the same installation file and Home.
The rollback includes new arrivals and subsequent receipt changes.

## The complete request path

```text
CLI arguments                        User-visible response
scripts/paos.py  --------------------------> JSON / text / error code
       |                                      ^
       v                                      |
Validate installation and Project locator   |
paos_installation.py + paos_registry.py     |
       |                                      |
       v                                      |
Resolve Home and verify exact identity      |
paos_home.py + paos_workstation.py          |
       |                                      |
       +--> TODO:  paos_todo.py -------------+
       +--> Mail:  paos_mail.py -------------+
       +--> Notice:paos_notice.py ----------+
       +--> view:  paos_attention_service.py+
       |
       +--> Optional explicit outbound: runtime_injection.py
                                              |
                                              +--> native receiver / CAT
```

The first four steps are *normal local file operations*. They need no local
HTTP Dashboard. The outbound branch needs explicit target Contact and a live
external Runtime, and a successful transport receipt is **not** task completion.

## Read in five short passes

1. **Paths and identity:** `paos_installation.py` and `paos_registry.py`.
   Start with `ProjectRegistry.read_record` versus `register`. Compare it with
   a C++ class that stores a validated path and exposes different read/write
   methods. Observe that a lookup never calls `mkdir`.
2. **The worker's local state:** `paos_home.py`, `paos_workstation.py`, then
   `paos_todo.py`. Search for `parse_todo`, `write_todo` and
   `update_todo_current`. This is a small parser + guarded file transaction,
   not a distributed database. The checkbox is the one task-state field.
   For task relationships, follow `paos_task_links.py` from `change_link` to
   `view` and `blockers`. The owner stores a forward reference. Reverse reads
   use registered TODOs and the original Mail claim. `mail task-status --links`
   supplies the project view. `paos_mint.py` uses the existing event ledger
   to notify a waiting owner once per handoff, without clearing the condition.
3. **Communication:** `paos_mail.py` and `paos_notice.py`. Compare immutable
   Mail (content) and handled Notice (input-processing fact). They intentionally
   do not encode whether the underlying work is done. Handled, read inputs can
   be moved to an explicit external batch by `attention archive-input`; the
   original relative `Workstations/<agent>/...` paths stay usable with
   `attention history-read`. The dispatch envelope stays in place and a replay
   of the same `message_id` reports a missing delivery instead of recreating a
   second Mail or Notice.
4. **Assembly:** `paos_attention_service.py` builds views and composes the
   narrow writers; `paos.py` maps CLI arguments into these calls. Search for
   `build_parser`, then `main`, before reading the middle of its large file.
5. **External execution:** `paos_contact.py`, `paos_wakeup.py`,
   `runtime_injection.py`, `wakeup_native/codex_receiver.py`. Trace STOP,
   caller identity and the uncertain-delivery case. DSH is the loopback
   `wake-receiver` path; Codex/WorkBuddy retain their own transports. Do not
   call it in a real Desktop session while learning unless explicitly
   authorized.

## Source modules by responsibility

`paos_mint.py` is the replaceable business-checkpoint consumer. Task definitions
stay in TODO; `paos_todo.arm_checkpoints` is called by normal claim, doing and
stage entries only for explicit arrangements. `paos_phase_stop.executable_tasks`
is the shared evaluator. The existing content observer hosts one consumer and
receives registered TODO notifications without indexing Home contents. Explicit
CAT signals use the existing content journal; `mint_runs` reserves native calls
before submission and shares exact Mail source identities with normal reminders.
No transport, business completion state, or per-Harness scheduler is added.

`paos_presence.py` keeps explicit bound-session turn presence, earliest-time
gates, artifact-backed business nodes and explicit reread registrations in the
existing local journal. The same consumer evaluates sleeping responsibilities;
registration alone does not claim a reread or business completion.

| Module(s) | Why retained | Important boundary |
| --- | --- | --- |
| `paos.py`, `paos_orient.py` | CLI command dispatch and human-readable current entry | No parallel Project database |
| `paos_installation.py`, `paos_registry.py`, `paos_agent_numbers.py` | Installed paths, minimum Project/member location | Read-only operations do not create files |
| `paos_home.py`, `paos_workstation.py` | Stable Home path and new ENTRY/TODO | Never overwrite handwritten existing files |
| `paos_todo.py`, `paos_write_owner.py` | TODO parsing, writer ownership, lock/fingerprint safety | Only one canonical current task fact |
| `paos_todo_groups.py` | Project the original Tasks by optional work-group/CAT labels | Read only; no Work registry or second TODO |
| `paos_context.py`, `paos_team.py`, `paos_human_action.py` | Load responsible-role sources and apply attributable Human decisions | Exact reviewed content, one decision; ordinary members do not load the lead guide |
| `paos_content.py`, `paos_content_watch.py`, `paos_stage.py` | Keep observed source transitions, retained text and post-write consumption cursors | Old missing bytes stay explicit; registered cross-project sources do not transfer TODO ownership |
| `paos_rules_sync.py`, `paos_agents_common.py` | Reconcile the two System public blocks in the existing content observer | The System templates are authoritative, and each target keeps its local text |
| `paos_relations.py` | Read named topic relations and derive bounded neighbors/backlinks from Markdown | Explanations and source attribution remain the author's text; no independent graph store |
| `paos_exm_originals.py`, `paos_exm_publish.py` | Import explicitly selected native Human originals and commit cursors after publication | Unknown authors/cropped text stay gaps; source revisions and human edits survive restart |
| `paos_mail.py`, `paos_notice.py` | Immutable Mail and durable Notice | Input handled != task finished |
| `paos_input_cleanup.py` | Clean short-lived recipient inputs after task completion | Preserve business originals first; recipient tombstones suppress redelivery; unfinished task dependencies remain |
| `paos_attention_service.py`, `paos_agent_activation.py` | Compose Home, Mail, Notice and explicit activation | Do not invent an execution-state database |
| `paos_library.py`, `paos_guide.py` | Discover independent Workflow/Skill/Tool and support Guide diffs | Does not own the method documents |
| `paos_agents_common.py` | Verify/distribute marked AGENTS and WORK-LEAD regions | Keep project-specific text verbatim; explicit targets only |
| `paos_team_overview.py` | Derive PROJECTS/TEAM overview from Registry and files | Read-derived, not manually duplicated roster |
| `paos.py` team/peers `--summary` | Explicit compact structured roster for colleague lookup | Default full JSON/text unchanged; summary omits history and points to original paths |
| `paos_cat_cli.py`, `paos_cat_activation.py`, `paos_external_contact.py` | Explicit CAT/cross-agent communication adapter | No implicit CAT server |
| `paos_contact.py`, `paos_contact_package.py`, `paos_wakeup.py` | Registered native target, Contact generation and status | Manual reminders enter through `paos wake trigger` |
| `paos_external_contact.py`, `paos_wake_delivery.py` | Authorized external Mail and the shared reminder ledger | Replays return the original delivery result |
| `runtime_injection.py`, `codex_receiver_session_start.py` | One explicit submission and preparation from the manual Desktop Owner or trusted native Hook identity/current connection, scoped to that check and child | Never borrow another Home's thread/token or copy a receiver secret into Contact |
| `wakeup_native/codex_transport.py` | One installation-scoped Windows application connection, published by real Owner preparation and read before a new reminder | Fixed receiver caller; verified live host; no retry after native submission |
| `paos_cat_relay_windows.py`, `paos_cat_relay_wsl_client.py` | Explicit Windows/WSL CAT transport | No background poll or automatic fallback |
| `wakeup_native/*.py`, `workbuddy_extension/*.cjs` | Codex/WorkBuddy native transport implementation | Run only in an authorized native environment |
| `paos_backup.py`, `release_check.py` | Deliberate backup and release checks | Restore boundaries and source-only release checks differ |
| `check_architecture.py`, `verify.py` | Test architectural invariants and run isolated suites | Test pass is not production runtime validation |
| `Core/portable.py` | Create initial local config and validate external Library pointers | Never create/copy Libraries or Homes |
| `Core/front/` | Optional read/display UI and one shared request map | CLI survives when the board is off |
| `Core/front/paos_obsidian_bridge.py` | One JSON request from the current Obsidian vault | Reuses Board and CLI writers; no HTTP listener or business database |
| `Core/obsidian/` | Project panel and System CAT desktop plugin hosts | Bundles existing Vue components; CAT uses the existing backend |

## Follow an Obsidian action

The project plugin obtains its actual vault path from Obsidian and invokes
`paos_obsidian_bridge.py` once with JSON on stdin. The bridge matches that path
against the installation registry. `dispatch_request` in `paos_front_server.py`
is shared by the website and plugin; `Board` reads the original files and calls
the existing CLI writers for Human actions. Layout is saved in the project's
`.paos/ui/board.json`; connecting people starts a topic and does not edit TEAM.

A project dashboard skips CAT requests, so opening a vault needs no web server
or running CAT. Explicit Chat actions still use the existing CAT backend.
The project plugin opens the System CAT view with the known room ID. System's
plugin hosts the same mature ChatView and listens to the original event stream;
it does not create another room or message when navigating. Plugin settings
locate the installed tools and target vault; they do not hold Agent state.

## Learning exercises (all use disposable paths)

**A. Inspect the parser.** In a temporary directory, create a TODO via
`render_todo`, parse it with `parse_todo`, change a checkbox, and parse again.
Find which fields changed and which did not. Compare parsing to a C++ lexer:
syntax is recognized first, semantic validation follows.

**B. See optimistic locking.** Run a synthetic `update_todo_current` once
with a correct expected fingerprint, then repeat with the old fingerprint.
The second write must fail without overwriting the intervening content.
Compare this to compare-and-swap (CAS), with file bytes as the expected value.

**C. Separate messaging from work.** Read `send_mail` and `create_notice`.
Find the create-if-absent behavior and the explicit handling flag; note the
absence of any automatic change to TODO task completion.

**D. Follow a failed installation.** Run `portable.py plan`, then test
`portable.py init` with nonexistent external Library roots *only in a copied
source*. Observe that no `config/local` pair is published and no external
library directory is created.

## How the tests are organized

- `Core/tests/`: portable configuration, Project, TODO, board and integrated
  synthetic command tests.
- `source/tests/`: installation and native receiver contracts.
- `source/scripts/tests/`: cross-runtime injection and Contact diagnostics.
- `source/scripts/verify.py`: the orchestrator running these suites in
  independent processes. It does not start any external Runtime.

Use `python code/personal-agent-os/scripts/verify.py` from Core and
`node --test tests/cat-ui.test.mjs tests/cat-content.test.mjs tests/cat-drafts.test.mjs`
for CAT message invariants. The unified Vue workbench, component tests and local
build instructions are in `Core/front/ui/README.md`. Tests run on
synthetic Homes and mocked/local transports, not production credentials.

**Reading rule:** Look at one function's inputs, returned value, mutations and
exception conditions before reading its callers. Comments mark surprising
invariants, not obvious assignments. The program is the authoritative behavior
when a document and source disagree.

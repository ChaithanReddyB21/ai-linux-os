# AI Linux OS Product and Engineering Blueprint

**The product is an installable Linux daily-driver OS for PCs.** It needs to work as a normal computer before anyone configures AI. The AI then becomes a second worker on that computer, with its own desktop and inputs, plus a quiet system for recurring work. Lab 3 is one test fixture. It is not the market, the OS, or the feature limit.

**Product promise:** Keep using your PC while it works for you. Open the agent’s desk to watch or take over, see what it used and what it cost, and review its results before it makes a consequential change. No dedicated GPU or large model download is required for API-first operation.

# What the first supported release needs to be

The first supported release is complete enough for normal use: a documented installer; networking, displays, audio, Bluetooth and power management on listed hardware; normal file and app workflows; reliable updates; and a working recovery path. AI is optional at first boot. The same release must also ship a running separate AI desktop, an API provider integration, scoped task scheduling, an actionable daily brief, and reliable task receipts and spending limits. A video, launcher or isolated VM prototype alone is not an OS release.

| Part of the product | Must work for a daily driver |
| --- | --- |
| Desktop | Login and lock, search and launcher, window snapping and workspaces, notifications, browser, files, office documents, settings, accessibility and app installation. |
| Agent Desk | Runs next to the owner’s desktop, with no stolen input or focus. Watch, Stop and Take over work even while the agent is busy. Approved inputs enter; results return through review. |
| Personal organization | Today, calendar and deadlines, recurring jobs, task history and an approvals inbox. Scheduled jobs do not require a chat window or agent desktop to stay open. |
| AI control | Select provider and model, show what leaves the PC, account for usage, cap spend and time, recover from provider failure, and use the desktop with AI off. |
| OS care | Verified installation and updates, supported-device list, backup and restore, prior-system recovery, error reporting, and a path to install security updates before the base reaches end of support. |

# What the competition has already solved

| Benchmark | Already documented | Decision for ours |
| --- | --- | --- |
| [Windows Agent Workspace](https://support.microsoft.com/en-us/windows/ai/ai-features/experimental-agentic-features) | Preview documents a distinct account and session for concurrent work. | Treat separate input as table stakes, not a world-first claim. Win on a coherent user path from scheduling to live watch, approval and result. |
| [openKylin AgentOS](https://www.openkylin.top/news/4125-en.html), [release images](https://releases.openkylin.top/3.0/) | Bootable agent desktop with no-progress detection, session history, voice and human intervention. | Require failure detection and a usable handoff from the start. Never let a stuck routine click forever. |
| [deepin 25.3](https://www.deepin.org/en/deepin-25-3-release/) | Scheduling, scoped local-file retrieval, automation history and system snapshots. | Integrate calendar, deadlines and execution into Today without turning whole-drive search on by default. |
| [OSAIMA](https://github.com/Blehh13/osaima), [Nabu](https://nabu.im/) | Approved and undoable operations, task routines, and change-history review across these products. | Preview the actual output, not just an action list. Store a verifiable, conflict-aware receipt and reuse the approved steps locally. |
| [OpenClaw Automations](https://docs.openclaw.ai/automation/cron-jobs) | Schedules, isolated runs, event hooks and delivery policies in an agent tool. | Match the reliability, remove the setup burden: normal native UI for permissions, Test run, Pause, missed-run rules and notification behavior. |
| [COSMIC on Pop!_OS](https://www.system76.com/support/pop-basics), [Bluefin Control Center](https://docs.projectbluefin.io/control-center/) | Desktop tiling and workspaces; optional agent mode, diagnostics and OS management respectively. | Keep Linux fundamentals strong and keep the assistant optional. Never make the model the settings manager or boot dependency. |
| [KORA](https://press.kora.fun/) | Announced permission-scoped project workspaces and hybrid models; projected 2027 PC plans. | Borrow the organizing principle, not the feature count. Package repeatable project work while keeping the standard Linux desktop and documents accessible. |

Sources describe released products, previews or announced plans as marked. They establish overlap, not measured speed or maturity. No winner is claimed without side-by-side tests. The strongest combination to prove is a normal daily-driver desktop, a local concurrent visual workspace, useful routines, reviewed results and a real performance budget.

# A desktop people can understand on day one


The everyday shell should feel familiar. Use Plasma for normal desktop behaviors, not a new compositor written for branding. Keep the Start-style launcher, window overview and shortcuts users rely on. Add a native workbench rather than a permanent chat panel. Use a remappable shortcut; do not hijack keyboard layouts, tiling or screen-reader shortcuts. [GNOME’s overview](https://help.gnome.org/gnome-help/shell-introduction.html) and [COSMIC workspace controls](https://www.system76.com/support/pop-basics) are benchmarks for finding and arranging work without asking AI.

| View | Default behavior | User always has access to |
| --- | --- | --- |
| Desktop and launcher | Open apps or files locally first. AI suggestions are clearly marked and don't reorder the highlighted local result. | Native shortcuts, settings and search without account or network. |
| Today | A calm agenda with next meetings, deadlines, ready results and decisions. Each card links to its source and has one clear main action. | Brief settings, source freshness, snooze, and a way to dismiss. |
| Agent Desk | Taskbar status pill: Running, Waiting, Ready or Paused. Expand a live view only when needed. The guest cursor looks different from the owner's cursor. | Watch, immediate Stop, and Take over in a fixed location. |
| Review | A two-pane original/result view. Show data sent, selected effects, generated files and what cannot be undone. | Accept selected outputs, discard, open receipt or undo eligible writes. |
| Routines and Usage | Next run, what it can access, last outcome, budget and usage by task. | Dry run, edit, skip once, pause, restore or export a routine. |

Use warm light and charcoal dark surfaces, restrained accent color, native text scaling and meaningful status labels. No persistent blur or ambient animation. Validate keyboard-only use, screen reader labels and announcements, high contrast, 125–200% scaling, mixed-DPI displays and reduced motion. Live status changes must not force focus or overwhelm assistive technology. Start with a horizontal, two-pane desktop; reflow to stacked views on small displays. At large widths the Workbench can show a slim queue, wide real preview, and a Changes pane. Collapse to Preview and Changes tabs on small screens. Align original/trial scroll and zoom. When a source changed, disable Keep and offer Compare current. Project layouts can reopen chosen apps and files; don't claim to restore arbitrary unsaved app state. [Microsoft PowerToys already supports workspace layouts](https://learn.microsoft.com/en-us/windows/powertoys/workspaces).

# Four kinds of daily work

| Flow | What the assistant may prepare | What stays in review |
| --- | --- | --- |
| Start of day | Calendar and deadline brief, conflicts, stale-source indicators, priority list. Local rules can build the brief without model use. | Meeting changes, attendee communication, and any external send. |
| Project work | Collect selected files, open docs in guest apps, create working copies, draft a summary or a submission package. | Changes to originals, publishing, uploading, and project-specific credentials. |
| Inbox and browser | Summarize only authorized sources, organize references, fill drafts, leave tabs and context ready. | Sign-in, permissions or CAPTCHA handoff, payments, irreversible form submissions and communication. |
| End-of-day and monitoring | Summarize what changed and what failed, prepare tomorrow’s agenda, send quiet alerts for scoped conditions. | Carrying tasks forward or changing a routine’s scope, sources or spend without approval. |

**Organize Today around commitments, not summaries.** Show ‘I owe’, ‘Waiting on’ and ‘Changed’ with the linked source. If a deadline moves, display both dates and update only that confirmed task. For a meeting, gather authorized notes and decisions; show exactly which context is missing. Support a deliberate right-click or shortcut on a selected file, image or text with two or three relevant actions, not a blank chatbot for every command. [Windows Click to Do](https://support.microsoft.com/en-us/windows/ai/ai-features/click-to-do-do-more-with-what-s-on-your-screen) and [Apple Spotlight and Shortcuts](https://www.apple.com/newsroom/2025/06/macos-tahoe-26-makes-the-mac-more-capable-productive-and-intelligent-than-ever/) benchmark the selection-first approach.

Start connector support with the local task store and calendar import, then one calendar provider, then another only after sync reliability is proven. [Google Calendar scopes](https://developers.google.com/workspace/calendar/api/auth) distinguish free/busy from broader access; [incremental sync](https://developers.google.com/workspace/calendar/api/guides/sync) avoids re-reading the whole calendar. Start with the smallest usable scope and separate read access from writing. Show stale data honestly instead of inferring that nothing changed.

# The concurrent Agent Desk


**Recommendation: use one local QEMU/KVM guest for the first supported visual release.** The agent sees guest frames and sends input only to the guest. The person sees an optional live tile and retains the host desktop. Stop or Take over switches the guest input lease before allowing the next action. No host-input capture, host clipboard sharing, microphone, or shared home by default. Make guest system state disposable; import only selected files and return outputs through an explicit transfer. [QEMU’s display interface](https://www.qemu.org/docs/master/interop/dbus-display.html) and [system security guidance](https://www.qemu.org/docs/master/system/security.html) describe the starting primitives, not a guarantee that our implementation is isolated.

| Execution option | Good for | Tradeoff and choice |
| --- | --- | --- |
| Native typed connector or deterministic tool | Calendar reads, file packing, reminders and status | Fastest path and lowest idle overhead. Prefer it over GUI use whenever it can verify the same result. |
| Scoped browser/session | Tasks that only need a browser | Lighter than a full desktop; separate profile and explicit login. This must not be marketed as arbitrary native-app control. |
| Dedicated headless desktop under a separate user | Linux apps on low-resource machines without KVM | Candidate after qualification. Shares the host kernel, and must not be set up as sharing the owner's existing desktop. [GNOME Remote Desktop documents configuration modes](https://github.com/GNOME/gnome-remote-desktop/blob/main/docs/configuration.md). |
| Nested Wayland compositor or separate OS user/session | Exploring lower-memory visual support | Adds its own display and input surface. [Weston documents nested and headless backends](https://wayland.pages.freedesktop.org/weston/toc/running-weston.html), but a different Wayland socket alone is not a permissions boundary. Requires separate confinement and tests before shipping. |
| Local QEMU/KVM guest with 2D virtual display | Native GUI applications plus no host focus theft | Higher RAM and cold-start cost. Use hardware virtualization and an on-demand guest. Avoid guest 3D/passthrough in the first controlled profile; [QEMU notes 3D trust implications](https://www.qemu.org/docs/master/system/security.html). |
| Remote/cloud workspace | PC is off or underpowered | Different product mode with cost, files and location implications. No silently sending jobs off-device; keep out of the default release. |

**The boundary is enforced outside the model.** Use a host service for sessions and selected-file transfers, a separate local policy broker for access decisions, and an API adapter that gets only the allowed data. Virtual display, input and network are distinct permissions. Stop must block further guest input even if the model is still generating. A stalled session backs off or asks for help. On devices without adequate virtualization or resources, the desktop still works; make visual mode explicitly unavailable instead of controlling the owner’s screen or silently falling back to a remote worker.

# Scheduling and the model control plane

A scheduled job is a durable record, not a prompt in a timer. Store the owner, timezone, recurrence, input scopes, execution mode, allowance, notification rule, and next occurrence. Each occurrence gets a unique run ID, timestamps and a recoverable state. Warn, queue, skip or reconcile after sleep, shutdown, clock changes, expired credentials or a budget limit. Never blindly replay an external write whose outcome is unknown. Use [systemd timers](https://freedesktop.org/software/systemd/man/latest/systemd.timer.html) to wake the local scheduler as appropriate, not as the sole history of which jobs ran. A PC that is completely off cannot do local work. Example: after an 08:00–10:00 sleep, show one current brief, leave canceled times out, and don't run old jobs against stale events. A zero-model precheck can skip uneventful work, as documented in [Hermes script-only scheduling](https://hermes-agent.nousresearch.com/docs/guides/cron-script-only/).

[Microsoft Copilot Tasks](https://support.microsoft.com/en-us/microsoft-365-copilot/using-copilot-tasks) offers scheduled and interactive jobs with progress and takeover. [Gemini schedules](https://support.google.com/gemini/answer/17094710?hl=en) document timing and usage-limit effects; [Claude Cowork](https://support.claude.com/en/articles/13854387-schedule-recurring-tasks-in-claude-cowork) documents remote recurring execution. Our UI must say exactly whether a job runs on this PC and what happens if the machine is unavailable. No remote execution by stealth.

**Ship a strong API model, not a fixed name chosen by hype.** Test candidates on task completion with screenshots or native app state, input latency, recovery from a changed UI, safe refusal/stop, tool-argument correctness, and cost per successfully completed task. Run the same tasks and access scopes with each provider. Start with one winning multimodal provider, plus model-free routines and a visible offline fallback. Model responses never get automatic root or authorization. Add provider flexibility after one integration survives outages, simultaneous tasks and narrow permissions.


**Why completion needs evidence.** [OSWorld 2.0](https://arxiv.org/abs/2606.29537) found that its strongest tested configuration fully completed 20.6% of deliberately long tasks under a 500-step limit; this is a paper baseline, not a claim about today’s models or our success rate. It highlighted lost constraints and skipped checks. Give each task verifiable outcomes, preserve the version of its inputs, and recheck before approval. Distinguish Verified, Partial, Blocked and Outcome unknown; never use the model saying ‘done’ as the completion test.

**Keep a local usage ledger.** Record provider and model, task and run, input/output/cache tokens when returned, latency, tool charges when known, and estimate versus reported value. Reserve a worst-case allowance before each call, including output headroom; concurrent tasks cannot all spend the same remaining budget. Cap time and requests too, because a cheap looping agent still harms battery and trust. If a network error makes a charge uncertain, mark it unknown and reconcile if the provider exposes it. Show the next allowed action rather than silently routing to a more expensive provider. Usage in other apps is out of scope unless the user authorizes a compatible account-level read.

**Data and retention:** keep OAuth and API credentials in the keyring, never in the image, workflow exports or logs. Before a planned cloud call, show provider and data scope; use only selected excerpts or agent-session frames, not the owner's whole screen or disk. Prefer useful action receipts to long-lived screenshot recordings. Users can delete retention, revoke connectors, and export their own local tasks and routines without secrets. Public Gmail integration is not a small feature: [Google classifies several Gmail scopes as restricted](https://developers.google.com/workspace/gmail/api/auth/scopes). Start with local reply drafts, then evaluate connector review and data obligations before wider rollout.

# The normal Linux desktop is part of the product

Use a pinned, supported Fedora Kinoite release as the recommended first base, and stock KDE Plasma for the supported shell. Keep the image customization small enough to update upstream. Prefer one app/install model that users can understand: ordinary apps via a documented catalog where available, first-party system updates through the image, and project development environments kept out of the system image. [Flatpak](https://docs.flatpak.org/en/latest/basic-concepts.html) and [portals](https://docs.flatpak.org/en/latest/portal-api-reference.html) provide application distribution and scoped OS features; actual permissions on each bundled app still need review.

Daily-driver checklist: first-boot without network or an AI account; a browser and PDF/office document workflow; app install/update/remove; printing and scanning on named devices; external display and mixed scaling; Wi-Fi/Bluetooth and recovery after sleep; camera/mic permission UI; encrypted local storage and practical backup; manual UI for every advertised system setting. Publish supported hardware by tested desktop and features, not by a claim that a CPU family works everywhere.

**Migration and compatibility:** offer VM or spare-disk testing first. Never enable destructive disk actions from the assistant. Document import of selected files, bookmarks and calendar data without collecting passwords. Give Windows users a compatibility checklist before they switch. Microsoft lists [Windows and macOS for Microsoft 365 desktop apps](https://support.microsoft.com/en-us/office/system-requirements/system-requirements-for-microsoft-365-for-home-use), not native Linux versions; browser suites are a separate option. Valve documents [per-title Proton and anti-cheat support](https://partner.steamgames.com/doc/steamdeck/proton). Check required apps individually. Don't advertise a Windows replacement to someone who depends on unsupported software or devices.

# Low RAM CPU load and battery use are release gates

A lean idle footprint is more valuable than a lightweight marketing theme. Keep the assistant off at boot except for the minimal scheduler and status process. Use deterministic tools for reminders and cached summaries, on-demand guest launch, one visual worker by default, image capture only when the task needs it, and progress via event updates rather than polling. On battery, stop streaming when nobody watches, defer non-urgent visual jobs, and pause if foreground responsiveness falls below budget.

| Hardware tier | What to qualify |
| --- | --- |
| Minimum candidate | An older x86-64 UEFI laptop with Intel iGPU, 8 GB RAM and SSD. Verify normal desktop, undocked sleep, browser and one calendar/file routine side by side. Visual agent gets no support claim unless it passes. |
| Standard visual candidate | 16 GB x86-64 with KVM-capable Intel and AMD iGPU laptops. Verify real agent UI tasks, concurrent typing, stable sleep/wake and losing/reconnecting a secondary display. |
| Discrete and hybrid | Named NVIDIA and AMD devices, recording exact driver, firmware and monitor connection. Test internal display and dock separately; external connections can change power behavior. |
| Not supported initially | Arbitrary ARM devices, unusual controllers, legacy x86 and older GPUs, until tested. Support requires a named configuration and a regular retest, not one successful boot. |


**How to measure:** test the same machine on stock base and our image, controlling kernel/driver, brightness, refresh rate, network and power profile. Alternate at least three paired runs for idle, ordinary edit/browse/video, and edit/browse/video with a fixed AI workload. Log cgroup memory and CPU for assistant services, percentiles for foreground input feedback, state after suspend, and battery watt-hours over a timed run or a repeatable hardware power measurement. [systemd resource controls](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html) and [UPower energy fields](https://upower.freedesktop.org/docs/Device.html) are sources for instrumentation. Treat these results as hardware-specific, not extrapolated battery life for every PC. For supported hardware, run 20 real suspend/resume cycles per test unit with lid, AC/battery and display scenarios, and test secure lock, reconnect and no duplicate actions. Record the actual sleep mode rather than force one globally ([Linux sleep states](https://docs.kernel.org/admin-guide/pm/sleep-states.html)).

**Proposed initial targets, not test results:** under 250 MiB extra idle RAM with the guest off, under 1% average of one CPU core at idle, under 10% foreground slowdown with the standard agent workload, and zero host input interference. Treat more than +0.3 W of idle draw against the stock control as a regression to investigate. Never hide a failed threshold by disabling an advertised feature during the benchmark.

# Installation updates and recovery

Plan the installer and releases alongside the agent, not after the UI is done. Produce a verified installer and recovery path for each supported architecture. Sign release artifacts, verify what signs the update image, and separately test that the actual UEFI boot chain and required kernel modules work with Secure Boot. A signed installer download is not proof that Secure Boot or signed update enforcement works. [Fedora Secure Boot](https://fedoraproject.org/wiki/Secureboot) documents the platform chain; [bootc security](https://bootc.dev/bootc/bootc-security.7.html) describes image-trust considerations if bootc is used.

Keep stable and testing channels. Pin the base digest and dependencies; publish current changes, tested device configurations, known gaps, and a security contact. Stage critical changes with canary devices and know which previous image to boot if installation fails. Do not silently rebase user devices. Track pending security updates and upstream support deadlines; maintain an explicit stop-support policy. Use [Fedora’s validation approach](https://fedoraproject.org/wiki/QA:Release_validation_test_plan) as a starting point for VM and real-hardware gates. Promote the same tested signed artifact from Nightly to Pilot to Stable, not a fresh rebuild at each gate. Service bootloader and firmware updates separately rather than assuming a base image update refreshes them. Browser, app runtimes, and OS base all need monitoring.

| Recovery control | What it does not undo |
| --- | --- |
| Boot previous deployment | The AI app's own state migrations, personal files and remote changes may persist. Test the previous app version against the migrated data instead of assuming compatibility. |
| Undo one task | Only supported local outputs still matching the approved receipt. Never promise reversal of a sent email, upload, payment, changed remote account or API charge. |
| Restore user backup | Loss after the backup point. Test restoration to a clean VM. Start recurring tasks paused after recovery so old schedules and approvals do not replay. |

Install-time pitfalls to test: interrupted download, wrong drive warning, encrypted disk setup, inadequate space, lost network, missing driver, app rollback and previous-deployment boot. Preserve the owner’s data by design. A primary Windows disk isn't a test target. Test on a spare drive and clearly document recovery-key prerequisites before touching dual-boot configurations.

# Release ladder and evidence

| Gate | Required deliverable | What blocks promotion |
| --- | --- | --- |
| 1. Engineering image | Bootable pinned image plus a native shell scaffold, basic installer and local Agent Desk running side by side. Build scheduler and usage store independently. | Host focus/input leakage, guest reads unapproved files, failure to boot or recover in the supported VM. |
| 2. Private alpha | Spare-disk installs; normal desktop baseline, one model, reviewed area for outputs, two routines and an accurate ledger. Test mixed work with browser, files and calendar on named Intel and AMD systems. | Unwanted writes, repeated external writes, unable to Stop, freezes, broken sleep or unverified update trust. |
| 3. Daily-driver beta | Tested hardware page, accessible first boot, reliable application updates, backups, release channels and recovery. Add trouble reports with sanitized logs. | Cannot restore a clean device; ordinary work fails with AI disabled; unresolved security or data-loss issue. |
| 4. Supported release | Signed artifacts, documented supported devices, upgrade guarantee only for tested paths, explicit limits and a maintainership plan. | A required security, recovery, accessibility or performance test is failing or unrun. |


**Evidence suite:** in 30 minutes of normal foreground work, run 20 benign guest tasks and record any unexpected cursor or focus changes. Test API quota, duplicate wakeups, time zone changes, revoked connectors, guest crash, Stop mid-action, takeover, stale result, missing network and owner session lock. Have users navigate with keyboard and screen reader, locate a dismissed review and distinguish staged output from committed work. Compare the same daily preparation workflow against the user's Windows baseline and stock KDE on comparable hardware. Measure completion and errors, not just visual preference. Show the test traces, known failures and conditions under which the AI is disabled. Run counterbalanced user sessions on the same PC, include keyboard and zoom users, and record cold/warm times independently of model latency. Check whether people can identify the destination, understand what the model saw, rediscover a dismissed review and recover if the source changed.

**Community and extensibility:** publish a versioned, declarative recipe schema and safe sample fixtures once the core is stable. Provide a local offline validator and simulator so contributors can preview expected diffs. A recipe must declare inputs, allowed actions, network use, spending ceiling, time limit and supported undo. Pin the reviewed version and re-review new capabilities after updates. No arbitrary shell or installation hooks in the first recipe format. Keep signing credentials away from contributor test jobs. Publish security reporting and supported-version instructions before external installs.

**Ownership and scope:** Linux image and maintenance, native UX, agent executor and isolation, provider and scheduler, connectors/data, and release QA are six workstreams. This is sustained product work, not six demos. Use a private code repository by default unless the owner chooses otherwise. Publish only the approved showcase or artifacts. No implementation, purchase, account connection, or change to the user's PC is part of this research.




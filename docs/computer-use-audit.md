# Computer-use audit: is this the best way to do it?

> Historical audit. The direct Anthropic, Gemini, and Ollama integrations and the optional Jev service described below have since been retired. Chat and computer-use selections from older versions require a one-time selection in the model picker. OpenAI-compatible endpoints remain available.
## GPT transport review on fork dev at `3554980a`

The following observations update the older roadmap below.

- **Request path.** Spotlight supplies the selected model (or configured computer-use override) to the Python agent. The OpenAI adapter constructs streamed Chat Completions requests directly with urllib. It declares local function tools, decodes streamed tool arguments, and dispatches the approved call. The native bridge uses NDJSON to ask QML for a session gate, window focus or capture. The next request contains a tool message for the result and a user image part for an attached screenshot. This checkout has no OpenAI SDK or native Responses computer-call loop on that path.
- **Control and verification.** The grant persists between turns. Each batch step checks cancellation and the native gate. A mutation can be refused while the user has control. Targeted focus checks the live compositor window and workspace before input. Post-action AT-SPI observations or fallback images give the model evidence of the outcome. An input backend reporting success alone cannot establish that the requested task succeeded. Cancellation is checked between stream events and steps, so a blocked HTTP read or in-flight native call can delay Python cancellation.
- **Coordinates and observation cost.** Preview coordinates are divided by the JPEG resize factor, offset by the physical crop, divided by the selected monitor scale and translated by its logical origin. PR #21 at `19cdbdc9` normalizes monitor IDs for focus and changes QML capture geometry. The Python fixture covers coordinate arithmetic. Live compositor behavior across rotated and mixed-scale outputs still needs hardware verification. The default final observation collects the AX tree and falls back to a screenshot when unusable. Intermediate batch mutations skip this default observation. Explicit capture, encoding, tool round trips and post-action observation still contribute latency.
- **Payload measurement.** With two synthetic 96 KiB image buffers, a mocked capture and the OpenAI adapter intercepted before HTTP, the serialized one-tool fixture request fell from 393,829 to 131,637 bytes. Both requests had one image part. Tool text fell from 262,417 to 233 bytes. Previously, intermediate and final captures remained in nested step results after the agent extracted the final image. This bypassed history image pruning and sent the encoded bytes to QML. The batch result now carries step metadata and exposes the final image once for normal attachment handling. Byte counts describe this fixture only. Provider tokens, billing, model accuracy and wall-clock inference latency were not measured.
- **API-key route.** An explicitly selected, compatible Responses model could consume native computer calls in a future adapter. It would need to map the call ID, ordered actions, screenshot output and safety checks to the existing session and approval gates. Existing generic GPT function calls can use the payload fix immediately. [OpenAI computer-use guide](https://developers.openai.com/api/docs/guides/tools-computer-use)
- **ChatGPT-plan route.** The preview requires streamed, stateless Responses requests with supplied history, and supports namespaced local functions. Hosted computer use is unavailable on this route. The sign-in adapter can translate local tool calls and images while retaining the existing approval and verification path. Endpoint selection, namespace/ID mapping and history assembly belong to the auth/transport integration. Plan acceptance of an actual request remains untested here. [OpenAI preview limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)


**Verdict: not competitive with Codex-class computer use.** The shape is right
(hybrid accessibility + screenshot pixels, session grant, tree-first observe).
The loop, observation, Linux a11y coverage, and input backends are not.

This is an audit and roadmap, not a rewrite. Claims about Ambxst[+] are from
this checkout. Claims about Codex / Claude / peers are labeled **public**
(docs, blog, API reference) or **inferred**.

HUD / takeover UX was recently hardened (exclusive keys, pointer unlock on
approval, session end on agent `done`). Those are treated as settled unless
they cap capability.

**Must-fix before the next CU harness build:** purge `gemini-2.0-flash`
(shut down; inaccessible). Do **not** pin Spotlight or computer use to
`gemini-2.5-flash` (or any other Flash ID) — 2.5 is still old, and a
Google/OpenRouter key cannot be assumed. Computer use uses the user's
currently selected Spotlight/session model (`lastAiModel`). If that model
lacks vision, raise an error, leave computer use, and do not fall back.
Full inventory, LLM-optimality findings, and an implementer checklist are
in the follow-up section at the end of this note.

**Implementation status (this branch):** harness + dead-2.0 purge +
current-model vision gate shipped. See the checklist at the end.

---

## Architecture map

```
  Spotlight model  (current lastAiModel / session model; dead gemini-2.0-flash purged)
        │  tool_calls: request_computer_use / use_computer
        ▼
  scripts/ai/agent.py          NDJSON stdin/stdout, no iter cap while CU granted
        │  native_request()    round-trip, AGENT_WAIT=120s
        ▼
  Ai.qml → NativeToolBridge.qml
        │
        ├─ computer_use_session  ComputerUse.qml (begin/end/gate/inject_*)
        ├─ use_computer          screenshot / focus / move / resize / cursor
        └─ get_windows           AxctlService clients
        │
        ▼
  QML native side                         Python local side
  ───────────────                         ─────────────────
  grim (Screenshot.captureSilent)         AT-SPI D-Bus walk (atspi.py)
  hide HUD 50ms then capture              JPEG downscale (screenshot.py)
  Axctl/hyprctl focus + verify            ydotool clicks / wheel / drag
  hyprctl device disable (mice)           wtype type; hyprctl sendshortcut
  exclusive layer-shell keyboard          compositor movecursor (eased)
  frame ring + HUD                        doctor.py readiness
```

**Control plane:** `request_computer_use` then `use_computer` in
`scripts/ai/tools/computer_use.py`. Policy lives in
`scripts/ai/execution_profile.py` (`computerUse`: Never / AlwaysAsk /
AlwaysAllow; default **Never** in `config/defaults/ai.js`).

**Session plane:** `modules/services/ComputerUse.qml`. Begin starts ydotoold
and AT-SPI if missing, disables physical pointers, applies a Hyprland
`no_screen_share` layerrule, and puts the HUD on
`ambxst+:computer-use`. Gate refuses mutating actions while the user has
control, is steering, the session is ending, or the lockscreen is up.

**Observe plane:** `action=snapshot` is tree-only (windows + AT-SPI, no
image). `action=screenshot` is grim PNG → optional ImageMagick crop →
Python JPEG ≤1280px, q70, 2 MiB → base64 attachment. Agent keeps the newest
**2** images (`MAX_IMAGE_ATTACHMENTS` in `scripts/ai/agent.py`).

**Act plane:** AT-SPI `DoAction` / `SetTextContents` when
`element_index` resolves and the first action is click/press/toggle;
otherwise compositor cursor + ydotool. Keys prefer `hyprctl sendshortcut`,
then axctl, then wtype, then ydotool. Window move/resize/focus go through
Axctl/Hyprland only.

**End:** QML session and Python grant both die on agent `done` / error /
cancel (`Ai.qml` `finishComputerUseSession`). Skill text tells the model to
call `request_computer_use` again for another pass.

axctl-plus is the compositor IPC daemon. Hyprland implements
`MoveCursor` / `SendShortcut` / `GetCursorPosition`. Niri and Mango return
`ErrNotSupported` for all three (`pkg/ipc/niri/client.go`,
`pkg/ipc/mango/client.go`). Computer use is Hyprland-shaped with a
ydotool/wtype escape hatch, not compositor-portable.

---

## Current design choices (confirmed)

| Surface | Choice | Where |
|---|---|---|
| Action representation | Hybrid: `element_index` → AT-SPI; pixel `x/y` in **attached image** space | `UseComputerTool`, `coords.preview_to_logical` |
| Snapshot | Tree + windows, **no screenshot** unless `screenshot: true` | `computer_use.py` `_dispatch("snapshot")` |
| Public tree | Cap 150 nodes, 200 chars text; slim `frame: [x,y,w,h]`; raw `bounds` stay runtime-only | `atspi.public_tree` / `slim_node` |
| Pixel clicks | Require a prior screenshot; last-shot meta maps scale/crop/origin/monitor scale | `PIXEL_SHOT_NEEDED`, tests |
| Cursor | Hyprland `hl.dsp.cursor.move` **teleport** (one dispatch + 30 ms settle). Drag interpolates while the button is held. | `input.movecursor` |
| Click / scroll / drag | ydotool uinput; **never** `ydotool --absolute`. Click prefers AT-SPI DoAction, then cached bounds center, then pixels. | `input.py` `click`/`scroll`/`drag`; `UseComputerTool` |
| Type | `wtype` stdin; ydotool `type --file -` fallback | `input.type_text` |
| Key chords | `hyprctl dispatch sendshortcut` to `activewindow` or address | `input.press_key` |
| Wait | `time.sleep`, cap 5 s, then harness tree observe | `WAIT_CAP_MS` |
| Observe after act | Default `observe: tree` after click/type/key/scroll/drag; JPEG iff `tree_usable` is false | `_attach_observe` |
| Type follow-up | `focused_from_nodes` on the last/new snapshot — **no** `focused_element()` re-walk | `computer_use.py` `action == "type"` |
| Screenshots | grim `-c` (cursor on), per-monitor or window crop, JPEG 1280/q70 | `Screenshot.qml`, `screenshot.py` |
| Multi-monitor | `Quickshell.screens` origins + per-output scale; pick focused monitor | `ComputerUse.screenList` / `pickScreen` |
| Focus | Axctl `focuswindow`, poll up to 20×50 ms, `verified` flag, 50 ms settle | `focusTimer`, `FOCUS_SETTLE` |
| Session lifetime | Held until Stop / lock / error / `end_computer_use`. Assistant `done` leaves the grant; QML `grantedIdle` unlocks the pointer. | `Ai.qml`, `ComputerUse.markAgentIdle` |
| Round-trips | Every action: native `gate`; type/key also `inject_begin`/`inject_end`; screenshot is a second native call | `_one`, `_with_inject`, `_capture` |
| Safety | Session ask once; regex + `critical: true` for pay/send/purchase; lockscreen blocks; Jev may only **add** review | `action_is_critical`, `require_critical_review` |
| Human takeover | Disable physical mice (not keyboard-named devices); exclusive HUD keys; replay compositor binds; unlock pointer in `approvalWait` | `ComputerUse.qml`, `ComputerUseHud.qml` |
| Default model | **current Spotlight selection** (`lastAiModel`). Fresh `defaultModel` is empty; restore is last saved, then first configured catalog model. Dead `gemini-2.0-flash*` remaps to empty (not to 2.5 Flash). CU never switches models; vision-less models error and exit CU. | `config/defaults/ai.js`, `scripts/ai/models.py` |

---

## Gap analysis vs Codex-class computer use

Sources:

- **Public — Claude:** [Computer use tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool.md), [best practices](https://claude.com/blog/best-practices-for-computer-and-browser-use-with-claude) (1280×720, screenshot-pixel coords, `zoom`, batched member tools, screenshot after a batch).
- **Public — Codex / ChatGPT CU:** [ChatGPT Computer Use](https://learn.chatgpt.com/docs/computer-use) (macOS Screen Recording + Accessibility; Windows takes the foreground; app allowlist). Codex harness loop: [Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/).
- **Public / third-party — open-codex-computer-use:** [On Computer Use](https://web.navan.dev/posts/2026-08-19-on-computer-use.html) (`get_app_state` = screenshot **and** AX tree; semantic click prefers `element_index`; post-action state recapture; Windows UIA / Linux AT-SPI / macOS AX). Treat as a description of that runtime, not an official OpenAI spec.
- **Inferred:** Codex macOS background cursor (separate from the user’s pointer) from the Codex CU demo talk. Not independently re-verified here.

### Clicking / pointing / dragging

| | Ambxst (confirmed) | Best-of-breed (public / inferred) |
|---|---|---|
| Semantic click | AT-SPI `DoAction` only if the **first** action name is click/press/toggle | AX/UIA InvokePattern **or** AX press; richer action vocabulary |
| Pixel click | Image pixels → logical via last shot; **refused** without a shot | Screenshot-pixel coords with a stable full-display space |
| Drag | ydotool button-down, eased move, button-up | Interpolated motion; often compositor/CGEvent, not uinput |
| Missed clicks | No hit-test, no post-click observe, no bounds fallback | Recapture state; tree `frame` lets the runtime click the box if Invoke fails |

Ambxst already prefers `element_index`. It then throws away the information
that would make the fallback cheap: `slim_node` drops `bounds`, and click
does not use `GetExtents` when `DoAction` is absent. Pixel path then forces
a grim round-trip. Codex-class runtimes keep bounds on the runtime side even
when the model only sees an index.

Cursor easing is the wrong place to spend 80–350 ms. Codex’s flying cursor
**(inferred)** is a **display** cursor, not the targeting loop. Ambxst eases
the real compositor cursor **before** the click, via 4–8 `hyprctl` processes.

### Typing / chords / IME

wtype is the correct Wayland text path. It still bypasses IME composition
(CJK, dead keys). ydotool `type` is worse (uinput keycodes). `sendshortcut`
is Hyprland-only and the right call for Ctrl+C / Ctrl+Enter; Niri/Mango
cannot do it through axctl.

After every `type`, `focused_element()` walks AT-SPI again (up to 10 s,
400 nodes). That is a reliability check implemented as a second full
snapshot. Codex-class loops recapture **once** after the action, not a
second unrelated tree walk.

### Scrolling, focus, multi-monitor

Scroll is ydotool wheel ticks (`pages * 5`), optionally after moving the
cursor. No AX ScrollPattern, no DOM `scrollIntoView`, no “until element
visible”.

Focus is one of the stronger pieces: address/pid/class/title, terminal
`/proc` enrichment, verified flag, settle sleep. Multi-monitor origin +
per-output scale in `preview_to_logical` is correct and tested.

Still Hyprland-first. Window crop uses compositor logical `at`/`size`
times **one** monitor scale. Mixed-scale, XWayland, and off-screen windows
are flagged (`window_off_screen`) but not repaired.

### Screenshots / observation loop

This is the largest effectiveness gap.

Claude **(public):** dedicated `screenshot` and `zoom`; coordinates stay in
**full-screenshot** space after zoom; batches usually end with a screenshot;
the harness can attach one if the model forgets.

Codex-class **(public, open-codex-computer-use):** `get_app_state` returns
pixels **and** tree together; after an act, state is collected again because
the old tree is stale.

Ambxst **(confirmed):**

1. Snapshot has no image (good for tokens; bad when `tree_usable` is false,
   which is common on Linux).
2. Mutating actions return `{status: ok}` with no new tree and no pixels.
3. The model must spend a whole inference to ask for `screenshot` or
   `snapshot` again.
4. JPEG 1280/q70, no zoom. Dense UI (settings, IDE, 4K) becomes unreadable
   **and** click targets shrink to a few pixels.
5. Only two images survive in history; older visual context is dropped.
6. HUD hide is 50 ms opacity, not compositor `no_screen_share` as the
   capture path — `applyNoscreenshare()` sets the layerrule then
   `noscreenshare = false`. Doctor reports `hide_for_capture: true`.

Tree-first is the right default. Missing **forced observe after mutate** is
not.

### Action representation

Hybrid is the competitive design. Ambxst is halfway there:

- Good: index-based clicks, slim tree, `tree_usable` hint, skill says
  “screenshot only if the tree is empty”.
- Weak: no DOM/CDP browser path (Claude splits **browser use** from
  computer use **(public)**; Codex ships a browser extension **(public)**).
- Weak: public tree has no `frame`; model cannot point at “the node whose
  box is here”.
- Weak: one fat `use_computer` tool with 16 actions vs Claude’s 17 **member**
  tools the model was trained on **(public)**. Generic function-calling
  against a generic Flash enum will lose to a CU-trained toolset even with
  identical backends.

### Latency and round-trips

A routine pixel click, today:

1. Model tool call (LLM round-trip).
2. Native `gate`.
3. Optional native `focus` + ≤1 s poll + 50 ms settle.
4. `cursor_position` subprocess + 4–8 `hyprctl dispatch` + up to 350 ms ease.
5. ydotool click.
6. Next model call with **no new pixels**.

A screenshot:

1. Native `gate`.
2. Native `use_computer` screenshot.
3. Optional focus + 80 ms `raiseTimer`.
4. 50 ms HUD hide.
5. grim PNG to `/tmp`.
6. `convert -crop` or `cp`.
7. Python ImageMagick resize/jpeg.
8. base64 on the tool result, then another LLM call.

Claude **(public)** runs click → type → screenshot as **one model response**
(sequential batch). Ambxst `actions[]` exists but is ignored whenever
`action` is set, and is documented as non-visual (key/type only).
`use_computer` is not in `PARALLEL_TOOLS` (correct — mutations must be
serial) but there is no **ordered batch** path that ends with observe.

### Reliability (Wayland)

Strong instincts, fragile stack:

- Aim with compositor cursor, not ydotool absolute: **correct** on Wayland.
- ydotool for buttons: works only if ydotoold + `/dev/uinput` are alive;
  doctor knows this (`can_click`).
- Exclusive HUD keyboard vs wtype: `inject_begin` drops exclusive focus so
  typing can land. That is a race with the 15 s inject watchdog and with
  compositor binds.
- AT-SPI on Linux is optional in practice. GTK/Qt need
  `GTK_A11Y=atspi` / `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` **and a restart**.
  Chromium, Electron, games, canvases, and many Wayland clients will yield
  `tree_usable: false`. Codex on macOS has a much denser AX tree
  **(public: OS permissions model)**. Treating AT-SPI as equivalent is a
  dead end.
- XWayland windows are labeled, not specially clicked.
- IME: unsolved.
- Session teardown on `done` means a follow-up “now click Submit” pays
  another grant + doctor + AT-SPI launch.

### Safety / permissions

Better than a raw xdotool demo; weaker than ChatGPT CU **(public)**:

| Ambxst | Codex / ChatGPT CU (public) | Claude (public) |
|---|---|---|
| Default Never; session grant | Plugin install + OS permissions + **per-app** allowlist | VM/container advice; prompt-injection classifiers on screenshots; confirm consequential actions |
| Regex on labels (`Pay now`, `Send`, Ctrl+Enter) + optional Jev **add-only** | App-scoped + sandbox for files/shell | Classifier steers to confirmation |
| Lockscreen blocks; user steer blocks mutate | Windows: foreground takeover; macOS: can run in background **(docs)** | Isolate from credentials |

Regex critical-action detection is bypassable (icon-only buttons, localized
labels, “Confirm” that is not in the list). There is no app allowlist, no
domain allowlist for the driven browser, no screenshot prompt-injection
classifier.

### HUD / takeover

Recently fixed and **not** the main capability limiter: exclusive keys,
bind replay, pointer unlock on approval, double-Esc, Super+A, lock end,
`cu-stop` IPC. Two capability side-effects remain:

1. Grab ends on turn `done`, so the agent cannot keep the desktop across
   a user “yes, continue”.
2. Physical mice are disabled instead of a virtual pointer. That is a
   safety/UX choice that also prevents Codex-style “agent clicks in the
   other app while I type” **(inferred from Codex CU demo)**.

---

## What is already strong

- **Hybrid intent.** Tree-first snapshot, pixel fallback, JPEG-space
  clicks with real scale/crop/origin math. This is the Codex-shaped
  design, not 2024 screenshot-only CU.
- **Coordinate honesty.** Tests lock `preview_to_logical` and “pixel click
  requires last shot”. Claude’s whole “don’t let the API resize behind
  you” lesson is already applied.
- **Fail-closed policy.** Default Never; tools not advertised; lockscreen
  and steer gates; critical path still asks after grant.
- **Doctor.** Binary/socket/uinput/AT-SPI/grim probes before the model
  flails.
- **Focus + window targeting.** Addresses as strings, terminal `/proc`,
  verified focus. Matches axctl’s “IDs are strings” rule.
- **Wayland-correct aiming.** Compositor `movecursor`, not absolute
  ydotool. Documented in `input.py`.
- **Shell-native HUD.** Hide-for-capture, frame ring, steer box not in
  the grim. Capability aside, this is a real desktop product, not a
  VNC bot.

## What is mediocre

- Observation: no recapture after mutate; no zoom; JPEG 1280/q70 as the
  only visual; two-image history.
- Round-trips: native gate + grim + convert + ImageMagick + LLM, per
  step; `actions[]` too weak to replace Claude batches.
- AT-SPI used as if it were macOS AX: 10 s D-Bus BFS, 150 nodes to the
  model, bounds dropped, extra full walk after `type`.
- Input split-brain: hyprctl cursor, ydotool buttons, wtype text,
  sendshortcut chords. Each has a different failure mode.
- Session = one turn. Competitive CU is a **held desktop**, not a grant
  that dies when the model says hello.
- Model: generic Spotlight model, default Flash, generic JSON tool.
  Backends cannot outrun that.
- Hyprland-only cursor/shortcut in axctl; Niri/Mango are stubs.
- Safety: label regex, no app allowlist, no injection classifier.

## What is a dead end

Do not invest further in these as the **core** loop:

1. **Eased compositor cursor as targeting.** Teleport to the click;
   animate a HUD cursor if you want theatre.
2. **AT-SPI-only semantic UI.** Keep it as a fast path for GTK/Qt. Linux
   CU that works in browsers and Electron needs DOM/CDP or pixels+zoom.
3. **ydotool absolute coordinates.** Already rejected; stay rejected.
4. **Per-action native `gate` as a QML round-trip.** Gate in the Python
   process against a cached session flag; QML pushes steer/lock/end
   events.
5. **Re-grant every turn.** User already approved the desktop.
6. **Copying Claude “screenshot every action” blindly.** Tokens and grim
   will drown Flash. Recapture **cheaply** (tree, or one JPEG) from the
   **harness**, don’t make the model ask.
7. **Disabling the user’s mice as the isolation model.** Fine as a v1
   safety lock. Not how you get background CU. Virtual pointer /
   `zwlr_virtual_pointer` / Hyprland virtual device is the path.

---

## Ranked recommendations

Impact: **E**ffectiveness (task success), **F**fficiency (latency/tokens),
**R**eliability. Effort is engineering scope, not calendar time.

### P0 — harness, not HUD (quick wins)

1. **Harness-side observe after mutate** (E/F, small)
   After click/type/key/scroll/drag, default `observe: "tree"`. If
   `tree_usable` is false, take one JPEG. Stop making the model spend an
   inference to see whether the click landed.
   Files: `scripts/ai/tools/computer_use.py`, skill text.

2. **Teleport cursor; drop targeting ease** (F/R, tiny)
   `movecursor` one `hyprctl`/`axctl` dispatch. Keep a 30 ms settle if
   needed. Optional HUD cursor for humans.
   File: `scripts/ai/computer_use/input.py`.

3. **Click `element_index` via cached bounds when `DoAction` is missing** (E/R, small)
   Runtime already has `bounds` on the fat tree. Map extents → logical →
   ydotool. Do **not** dump bounds into the model payload if you want to
   keep tokens slim.
   Files: `atspi.py`, `computer_use.py` click path.

4. **Stop the post-`type` full AT-SPI walk** (F, tiny)
   Use `focused_from_nodes` on the last snapshot, or skip. The current
   `focused_element()` is a hidden 10 s worst case.
   File: `computer_use.py` `action == "type"`.

5. **Auto-screenshot when snapshot `tree_usable` is false** (E, tiny)
   One extra grim only when AT-SPI is empty. Skill already tells the
   model to do this; the harness should.

6. **Ordered action batch that may end with observe** (E/F, small)
   Honor `actions: [{click},{type},{screenshot}]` even with a dummy
   top-level `action`, or split Claude-style member tools later. Serial,
   stop on first error.
   File: `UseComputerTool.execute`.

### P1 — observation quality (structural-ish)

7. **`zoom` / region capture in last-shot coordinate space** (E, medium)
   Claude’s rule **(public):** zoom image for reading; clicks stay in the
   **full** screenshot grid. Ambxst already has crop math. Add
   `action=screenshot` + `geometry` that **does not** rewrite
   `computer_use_last_shot` origin, or store a separate `zoom` payload.

8. **`get_app_state` native bundle** (F, medium)
   One QML hop: windows + focus + optional grim path. Python attaches
   tree + JPEG. Today snapshot is `get_windows` native + AT-SPI local +
   optional second native grim.

9. **Cache session flags in Python** (F, small)
   Push `user_control` / `steer_open` / `locked` on change. Skip native
   `gate` on every keystroke. Keep QML as source of truth for HUD.

10. **Wait-until** (E/F, small)
    Replace blind sleep with: poll tree hash or focused role, or grim
    pixel-hash, timeout ≤5 s, return the new state. Claude still has
    `wait` **(public)**; the winning harness observes at the end.

11. **grim JPEG / wlr-screencopy; skip double ImageMagick** (F, medium)
    grim can emit jpeg. Crop in one convert, or capture the window
    geometry in grim (`-g`) instead of full output + crop.

### P2 — competitive capability (structural)

12. **Session lives across turns until Stop / lock / timeout** (E, medium)
    User grant is for the **task**, not the first assistant message.
    Keep mice locked, keep last_shot and nodes. Re-ask only for
    critical actions. This is the single biggest product mismatch with
    “the agent is using my computer”.

13. **Browser path** (E, large)
    CDP or a Chrome extension for DOM, network, and
    `scrollIntoView`. Desktop CU stays for native apps. Claude and
    Codex both split this **(public)**. Do not scrape the web with
    grim+scroll when `exa_search` / curl already exist (skill already
    says this — enforce it in the tool description).

14. **Virtual pointer** (E/R, large)
    `zwlr_virtual_pointer_v1` or a Hyprland virtual mouse so physical
    devices stay enabled and the agent has its own cursor. Then
    background CU is possible. Until then, disabling mice is acceptable
    safety.

15. **App allowlist** (R, medium)
    ChatGPT CU **(public)** gates by app. Ambxst should at least
    constrain `focus`/`click` to the focused window at grant time plus
    an explicit extra-app ask.

16. **Provider-native computer toolset when the model is Claude** (E, medium)
    If `provider == anthropic`, advertise `computer_toolset_20260801`
    member tools and map them onto the existing backends. Do not expect
    Flash + a 16-way enum to match Opus+toolset.

17. **axctl cursor/shortcut for Niri, or document Hyprland-only** (R, medium)
    Stubs that return `ErrNotSupported` plus a ydotool fallback that
    cannot move the cursor absolutely = silent failure on Niri/Mango.

18. **IME / text-input** (R, medium)
    Prefer clipboard-paste or `text-input-v3` for non-ASCII. Keep wtype
    for ASCII and shortcuts.

### P3 — safety that matches the capability

19. Prompt-injection stance on screenshots (warn + force `critical`
    ask when the shot contains “ignore previous” / payment UI). Claude
    classifiers **(public)** are the bar; a small local regex/Jev on
    OCR or the tree is a start.
20. Do not send CU screenshots to Jev (already in the Jev plan). Keep
    that non-goal.

---

## Explicit non-goals / what not to copy blindly

- **Do not** screenshot after every action by default. Recapture from
  the harness; prefer tree when `tree_usable`.
- **Do not** switch to X11 xdotool. The compositor-cursor + ydotool-button
  split is the Wayland-correct split.
- **Do not** expose full AT-SPI dumps (object paths, 1000 nodes, raw
  text) to the model. Slim tree is right; bounds can stay runtime-only.
- **Do not** rebuild the HUD/takeover model unless a P2 virtual pointer
  needs it.
- **Do not** use Jev to *clear* a critical action (`require_critical_review`
  already add-only).
- **Do not** aim for macOS-style background CU before a virtual pointer
  exists; on Windows, even ChatGPT CU takes the foreground **(public)**.
- **Do not** treat axctl as a CU runtime. It is window/workspace IPC. CU
  input and a11y belong in Ambxst until a dedicated input protocol exists.
- **Do not** train or fine-tune a model in this repo. Pick CU-capable
  models and native toolsets; the harness is the lever we own.

---

## Evidence

Computer-use unit tests in this checkout (`python3 tests/test_scripts.py
TestComputerUse`): 19 tests, OK. They pin policy advertising, critical
asks after grant, JPEG/scale caps, compact tree, pixel-shot requirement,
preview→logical mapping, snapshot-without-image, cursor easing, and steer
blocking. They do **not** cover grim, ydotool, AT-SPI against a live bus,
or Niri.

Primary files:

- `scripts/ai/tools/computer_use.py`
- `scripts/ai/computer_use/{input,coords,screenshot,atspi,windows,doctor}.py`
- `scripts/ai/agent.py` (prune images, no iter cap, end grant)
- `modules/services/ComputerUse.qml`
- `modules/services/Screenshot.qml` (`captureSilent`)
- `modules/services/ai/NativeToolBridge.qml`
- `modules/widgets/assistant/ComputerUseHud.qml`
- `assets/ai/skills/computer-use/SKILL.md`
- `assets/ai/skills/screenshot/SKILL.md` (was teaching snapshot = grim)
- axctl: `pkg/ipc/hyprland/client.go` vs niri/mango `ErrNotSupported`

---

## Follow-up: is this optimal for the LLM?

Planning pass only. Goal: a modern model should succeed at CU **zero-shot**,
cheaply, without discovering the protocol by failing. Google’s model list
(updated 2026-09-17, [Gemini models](https://ai.google.dev/gemini-api/docs/models))
lists `gemini-2.0-flash` under **Previous models / Shut down**.

### Must-fix: purge `gemini-2.0-flash`

It is not “old but fine”. It is **shut down**. Leave it out of catalogs
and remap persisted IDs so restore does not keep a dead selection.

**Do not replace it with `gemini-2.5-flash` as a Spotlight or computer-use
default.** 2.5 Flash is still old, and pinning it assumes a Google or
OpenRouter key. Computer use must use whatever model the user already
selected (`lastAiModel` / current session). On grant (and before
screenshot-dependent actions) check vision. If the current model cannot
see images: raise a clear error, end the CU session (release grant /
unlock pointer), and surface the message. Never silently fall back to
another model or provider.

Fresh-install `defaultModel` / `defaultModels.gemini` stay empty so
`tryRestore()` uses the first configured catalog model. Dead
`gemini-2.0-flash*` IDs remap to empty for the same reason.

| Candidate | Why not (or why) |
|---|---|
| **Current Spotlight model + vision gate** | **Do this.** CU inherits `lastAiModel`. No CU-specific override. |
| `gemini-2.5-flash` as default | Still old; assumes a Gemini/OpenRouter key. Reverted. |
| `gemini-3.8-flash` | Original audit pin; not used. Same key assumption. |
| `gemini-flash-latest` | Hot-swap alias; repeats this outage class. |
| `gemini-2.5-computer-use-preview-10-2025` | Google’s **browser CU** specialist. Preview ID, will rot, wrong as Spotlight default. Filtered from the live catalog. |

Do **not** adopt Google’s native Computer Use tool in the same change as
the ID purge. That is a later mapping job (P2).

#### Inventory (every hit in this checkout)

| File | Role |
|---|---|
| `config/defaults/ai.js` | `defaultModel: ""` — first configured catalog model |
| `config/Config.qml` | `property string defaultModel: ""` — must match defaults |
| `modules/services/Ai.qml` | `lastAiModel` fallback is `Config.ai.defaultModel` (empty → catalog) |
| `scripts/ai/agent.py` | Constructor model empty until `init` / `set_model` |
| `scripts/ai/providers/gemini.py` | No Flash fallback id; uses the spec the session already has |
| `scripts/ai/models.py` | Dead 2.0 IDs remap to `""`; `model_supports_vision` fail-closed |
| `tests/test_scripts.py` | Vision gate + empty default assertions |
| `docs/computer-use-audit.md` | this note |
| `assets/ai/skills/*` | no pinned model IDs (good) |
| Nix / AGENTS.md / README | no hits |

Also migrate **persisted** `lastAiModel` in `StateService`. Existing users
who already ran Spotlight have `gemini-2.0-flash` saved; remap clears it
and `tryRestore()` falls through to `defaultModels` (empty) then
`models[0]` — the first configured provider model.

Not in-repo but real: `~/.config/ambxst+/config/ai.json` will keep the
dead ID until ConfigValidator / a one-shot remap rewrites it.

### Additional findings (ranked for the LLM)

Impact: **U**nderstanding (zero-shot), **T**okens, **D**ead config, **R**eliability.

#### P0 — the model has to fail to learn the protocol

1. **Skill is optional homework (U/T).** CU is advertised, then the
   system prompt says “Read the computer-use skill for details.”
   `read_skill` is a whole extra inference. Inline the skill (or the
   15-line subset the model actually needs) when `computerUse != Never`.
   Stop asking the model to fetch its own manual.
   `scripts/ai/agent.py` `apply_init`; `scripts/ai/tools/read_skill.py`.

2. **`snapshot` vs `screenshot` vs native `screenshot` (U).** Three
   names, two grim paths, one overlay. The screenshot skill previously
   told the model that `action=snapshot` *is* silent grim — that was a
   lie (`snapshot` has no image). Native `screenshot` is still
   advertised whenever `native` is enabled and **opens the human overlay
   with no pixels**. During a CU session the harness should deny or
   alias that tool to `use_computer action=screenshot`.
   `protocol.py` `NATIVE_WRITE_TOOLS`; `NativeToolBridge.qml`;
   `assets/ai/skills/screenshot/SKILL.md` (corrected in this pass).

3. **Fat `use_computer` schema (U).** One enum of 16 actions plus ~40
   optional fields (`element_identifier`, `relative`, `format`,
   `max_bytes`, `actions[]` that is ignored when `action` is set,
   `key` and `keys` duplicates, `move` vs `move_window`). Models
   guess `x/y` without a shot (hard-error `PIXEL_SHOT_NEEDED` — a
   wasted turn), or call `wait` expecting a new picture. Split into
   observe / pointer / keyboard / window tools, or keep one tool but
   **conditionally required** fields in the description and reject with
   the exact next call to make (`"next": {"action":"screenshot"}`).

4. **No harness observe after mutate (U/T).** Already in the main
   audit. Restated for the LLM: after click/type the model sees
   `{status: ok}` JSON. It must spend an inference to look. Codex/Claude
   recapture. This is the largest token tax that is not the JPEG
   itself.

5. **Session dies on assistant `done` (U).** Skill *teaches* “call
   `request_computer_use` again for another pass.” That is a product
   surprise encoded as protocol. A modern model that finishes “I clicked
   Open” then needs a user “now type the URL” pays grant + doctor +
   AT-SPI again. Hold the grant across turns until Stop/lock.

6. **Public tree has no `frame` (U).** `slim_node` drops `bounds`. The
   model cannot say “click the box I see at index 7’s rectangle” and
   cannot ground pixels to nodes. Runtime-only bounds for the click
   fallback (main audit P0.3) plus a 4-int `frame` on slim nodes is
   enough. Do not dump `object_ref`.

7. **Native tools have empty schemas (U).** `NativeTool.schema` is
   `{ properties: { args: { type: object } } }` with description =
   friendly name. `get_windows` / `focus_window` are how CU targeting
   starts. The model cannot see `address` is required. Real parameter
   schemas, even for non-CU native tools.

#### P1 — tokens and cost once the ID is live

8. **Gemini screenshots ride on `role: function` (U/R).**
   `gemini.py` puts `inline_data` on the same function turn as
   `functionResponse`. OpenAI correctly emits a **follow-up user**
   message with `image_url`. Anthropic puts the image **inside**
   `tool_result`. Gemini’s documented pattern is: functionResponse, then
   a user turn with the image (or `functionResponse.response` JSON
   only). Confirm against current Gemini tool+image docs in the
   implementation pass; if images on `function` are dropped, CU on
   Gemini is flying blind even after a screenshot. Tests today only
   assert the parts exist (`test_provider_image_fixtures`), not that
   the API accepts them.

9. **Gemini tool-call `id` is the function name (R).**
   `"id": fc.get("name")` in `gemini.py`. Two `use_computer` calls in
   one model response collide. Generate a unique id (`use_computer#1`).

10. **Post-`type` AT-SPI re-walk (T).** `focused_element()` after every
    type (up to 10s, 400 nodes). Snapshot already has
    `focused_from_nodes`. The type path should reuse that. Hidden cost
    plus a stale-tree warning that itself can time out.

11. **JPEG 1280/q70 × 2 kept, but every shot is a full monitor (T).**
    Default capture is the window crop if a window was targeted,
    otherwise the focused monitor. Models often omit `address` and get
    a 1280 wallpaper. Prefer last focused window crop. Add `zoom` later
    (main audit). Do not raise `MAX_IMAGE_ATTACHMENTS` until Gemini
    image plumbing is verified.

12. **Doctor + window list on grant (T, minor).**
    `request_computer_use` returns a full doctor blob (binaries,
    screens, windows). Keep `can_click` / `can_type` / `tree` hint;
    drop duplicate window lists that `snapshot` will send next.

13. **`actions[]` is a trap (U/T).** Documented as “ignored if `action`
    is set besides wait/key/type.” Models will set both. Either honor
    ordered batches (Claude-style) or remove `actions` from the schema
    until implemented.

14. **Thinking models (T, new).** `gemini-3.8-flash` is an agentic
    Flash; several 3.x models use thinking. Ambxst’s Gemini client only
    forwards `text` and `functionCall` parts — it ignores
    `thought` / `thoughtSignature`. If 3.8 emits thoughts, we may
    strip signatures the next call needs, or pay thought tokens without
    surfacing them. Verify `streamGenerateContent` against 3.8 before
    shipping the ID swap. Do not set a huge `maxOutputTokens` by
    default.

#### P2 — other dead / misleading surface

15. **Persisted last model / empty `defaultModels`.** Covered in the
    must-fix. Remap `gemini-2.0-flash*` in `extraModels` /
    `manualModelsJson` to empty (not to a Flash pin). Restore is
    `lastAiModel` then the first configured catalog model.

16. **`gpt-4o` only in tests** (`test_scripts.py` list_models mock).
    Fine as a fake catalog id; not a runtime default. Leave it.

17. **Google CU preview model in live catalogs.** `list_models.py`
    pulls every Gemini id containing `gemini`/`flash`/`pro`. Users will
    see `gemini-2.5-computer-use-preview-*` and `*-tts` / Live /
    image models. Filter the Spotlight picker to text+tools+vision
    chat models, or the next person will select a TTS endpoint and
    file a CU bug.

18. **System prompt vs skill vs code.** Three sources of CU truth.
    After inlining, make the skill the spec and generate the system
    blurb from it (or delete the “read the skill” line). Screenshot
    skill is now aligned; keep it that way.

### Concrete next-build checklist

Execute in this order. Do not start the P0 harness rewrite until 1–6
are done; CU on a dead model is zero success rate.

**A. Model ID + vision gate (must ship)**

- [x] Leave `config/defaults/ai.js` `defaultModel` empty (first configured catalog model)
- [x] Match `config/Config.qml` `defaultModel`
- [x] Keep `defaultModels.gemini` empty (do not pin Flash)
- [x] `scripts/ai/agent.py` constructor has no provider/model pin
- [x] `scripts/ai/providers/gemini.py` uses the session spec (no Flash fallback)
- [x] `tests/test_scripts.py` empty-default + vision-gate coverage
- [x] `Ai.qml` `lastAiModel` fallback is `Config.ai.defaultModel` (empty → catalog)
- [x] Migrate saved `lastAiModel` / `ai.json` `defaultModel` when the
      value is `gemini-2.0-flash`, `gemini-2.0-flash-001`,
      `gemini-2.0-flash-lite`, `gemini-2.0-flash-lite-001` → empty
- [x] Computer use uses the current Spotlight/session model; no CU override
- [x] Vision check on grant and screenshot-dependent actions; unsupported
      → error + end session; no silent fallback
- [ ] Smoke: `list_models` with a live key; `streamGenerateContent` returns
      text + a function call *(needs a live key; catalog filter unit-tested)*
- [x] Confirm 2.5 thought parts / signatures: thought text dropped;
      `thoughtSignature` forwarded on functionCall parts
- [x] Filter catalog entries that are TTS, Live, image-only, or
      `computer-use-preview` from the default picker (still allow
      manual override)

**B. Zero-shot protocol (same build if time; else immediately after)**

- [x] Inline computer-use skill into the system prompt when CU is on;
      remove “Read the computer-use skill for details”
- [x] While CU session is active, map or reject native `screenshot`
      (aliased to grim `use_computer action=screenshot`)
- [x] After click/type/key/scroll/drag, return tree (and JPEG iff
      `tree_usable` is false) without a second model call
- [x] On `PIXEL_SHOT_NEEDED`, include `"next": {"action":"screenshot"}`
      (and auto-capture when grim works)
- [x] Auto-screenshot when snapshot `tree_usable` is false
- [x] Click `element_index` via cached bounds if `DoAction` missing
- [x] Stop `focused_element()` after `type`
- [x] Teleport cursor (drop targeting ease); drag still interpolates
- [x] Give slim nodes a `frame: [x,y,w,h]` (runtime already has bounds)
- [x] Unique Gemini function-call ids; move screenshot `inline_data`
      off the function role onto a follow-up user turn
- [x] Real schemas for `get_windows` / `focus_window`

**C. Session / tokens**

- [x] Do not end the CU grant on assistant `done`; end on Stop / lock /
      error / `end_computer_use`. Idle grant unlocks the pointer
      (`grantedIdle`) and exclusive keys; next mutate re-locks.
- [x] Update computer-use skill HUD paragraph to match (no
      “request again for another pass”)
- [x] Honor ordered `actions[]` even when top-level `action` is set
- [x] Shrink doctor payload to blockers + `can_*` (no window dump)

**D. Explicit non-goals for that build**

- Do not switch Spotlight to `gemini-2.5-computer-use-preview-*`
- Do not implement Anthropic `computer_toolset_20260801` in the same PR
  as the ID swap
- Do not screenshot every action
- Do not raise JPEG size or `MAX_IMAGE_ATTACHMENTS` until Gemini image
  plumbing is verified
- Do not rewrite HUD/takeover

**Deferred (tracked, not Linux/Hyprland blockers)**

- Zoom / region capture that preserves full-screenshot click space (P1.7)
- `get_app_state` single QML hop (P1.8)
- Cache session flags in Python to skip per-keystroke native `gate` (P1.9)
- Wait-until tree/pixel hash (P1.10) — wait still sleeps then observes
- grim JPEG / skip double ImageMagick (P1.11)
- Browser CDP path (P2.13)
- Virtual pointer / `zwlr_virtual_pointer` (P2.14)
- App allowlist (P2.15)
- Anthropic `computer_toolset_20260801` (P2.16)
- axctl cursor/shortcut for Niri/Mango (P2.17) — skill documents Hyprland-only
- IME / text-input-v3 (P2.18)
- Screenshot prompt-injection classifier (P3.19)
- macOS AX (not this runtime)

### Tiny fix landed in the audit pass

`assets/ai/skills/screenshot/SKILL.md` no longer claims
`action=snapshot` is silent grim. The implementation pass also aliases
native `screenshot` during an active CU session.

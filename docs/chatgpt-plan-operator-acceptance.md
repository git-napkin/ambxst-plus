# ChatGPT plan acceptance runbook (operator-assisted)

This is a staged acceptance plan for the local Sign in with ChatGPT integration. It is not a command to enable pilots or use an account. Run each stage only when the operator deliberately starts it and is present to stop it.

The current `dev` snapshot (`3ab2e314`) is **not ready for the full sequence**:

- Text sign-in and the ChatGPT plan Responses route are wired in Settings. The plan route uses the public Responses endpoint and the selected account's OAuth token; it has no API-key fallback.
- The image diagnostic is hard-disabled in source: `PLAN_IMAGE_DIAGNOSTIC_PILOT_ENABLED = False` in `scripts/ai/chatgpt_plan_cli.py` and `planImageDiagnosticPilotEnabled: false` in `modules/widgets/config/AiPanel.qml`. There is no environment-variable override. Settings therefore shows **Pilot disabled** and cannot send the generated test image. Do not edit installed source or use an environment variable to bypass this. A separately reviewed code change must intentionally enable both guards before the image stage can run.
- Plan-route desktop functions require a model with explicit image capability and Computer Use not set to `Never`. The execution-profile default is `Never`. Settings can change this to `Always ask`; do not use `Always allow` for acceptance.
- OpenAI's current SIWC preview excludes the **native OpenAI computer-use tool**. Ambxst's plan route can send namespaced, app-owned local functions, gated by Ambxst's existing desktop consent. Describe the latter as local desktop controls; do not call it native OpenAI computer use.

## Before starting

1. Use a disposable local test account/workspace only if one is available and authorized for plan usage. The sign-in and inference stages consume that account's shared ChatGPT plan limits. They are not OpenAI API-key billing. Do not switch to a key-backed provider if sign-in or plan access fails.
2. Have the operator at the machine, with control of the keyboard and pointer. Close or hide personal, work, password-manager, messaging, financial, and other sensitive windows. Use a blank local test window containing only a synthetic marker such as `AMX-CU-TEST`.
3. Keep normal application logging. Do not enable verbose HTTP, OAuth, request-body, SSE, or screenshot logging. Never capture terminal output containing a callback URL, authorization code, bearer/refresh token, ID token, or full OAuth response. Do not copy credential files or inspect the OS keyring. The app should show connection state and verified account identity only.
4. Record the build commit, OS/keyring availability, stage outcome, selected provider/model slug, and whether the operator stopped the stage. Do not record tokens, authorization URLs, screenshot bytes, or personal screen contents.

## Stage 1 — text sign-in and one text turn

1. Open **Settings → AI → ChatGPT plan** and press **Continue with ChatGPT**. The app starts its loopback listener and opens the system browser. The operator reviews the ChatGPT consent screen and only proceeds if the app identity and requested plan access are expected.
2. Return to Ambxst[+]. Confirm Settings reports **Connected · ChatGPT plan usage enabled**. If sign-in is declined, the OS keyring is unavailable, the plan scope is absent, or the account identity is unexpected, stop here; do not try another provider as a silent substitute.
3. Select a model from this signed-in account's **ChatGPT plan** catalog. Send one harmless text prompt, for example: `Reply with exactly: AMX-PLAN-TEXT-OK`. Confirm the request used the ChatGPT plan model route and the completed response exactly matches. Treat errors, incomplete streams, and usage-limit responses as a failed stage; do not retry automatically.
4. Confirm logs and process arguments contain no credentials. The UI/model selection is evidence of the route; do not use token inspection as evidence.

**Expected evidence:** connected state with account identity, a `chatgpt_plan` catalog entry selected for that same identity, and one completed text response. The selected route must remain `chatgpt_plan`; this route must not use an API key.

## Stage 2 — generated image capability check

This stage is blocked in current `dev` until the two source guards above are changed in a reviewed build. Do not attempt it while Settings says **Pilot disabled**.

Once an explicitly reviewed build enables the pilot:

1. Confirm the selected catalog entry belongs to the connected account and is visible in its account-specific model list. This code only treats `input_modalities` containing the exact value `image` as positive image-capability evidence; it does not infer from a model name. If the field is absent, malformed, or does not say `image`, stop and report capability as unknown/unverified. The SIWC public model guide does not promise this metadata field is present for every account model.
2. Select that exact plan model and press **Check image input** once. This diagnostic sends a small generated PNG containing a one-time visual code. It must never capture or attach the desktop. It uses the selected account's plan route, no tools, `store: false`, and `stream: true`.
3. Count the capability as verified only if the result says **Image input verified for this account and model**. A transport failure, usage limit, incomplete response, mismatch, or unavailable capability is not proof that the model lacks images. Stop without retrying and preserve only the error category, model slug, and stage outcome.
4. Confirm no desktop screenshot or arbitrary file was sent. The result is short-lived and in-memory; sign-out, account/model/route change, or expiry clears it.

**Expected evidence:** the exact selected account and model slug, explicit catalog metadata, and one successful generated-image check. No screenshot evidence should exist for this stage.

## Stage 3 — one harmless local desktop observation

Proceed only after Stage 1 succeeds, Stage 2 verifies the exact selected model, and the operator intentionally authorizes a desktop test. This tests Ambxst's app-owned local computer-use functions; it does not test the unsupported native OpenAI computer-use tool.

**Screenshot disclosure before approval:** approving the **Request computer use** task starts the local session. After that approval, `use_computer` actions are permitted for the session. A snapshot normally returns the accessibility tree, but if the tree is unusable the app can automatically attach a screenshot to the result and send it to the selected ChatGPT plan model. There is no separate approval prompt before this fallback screenshot. Window targeting may fail or no window may be selected; in that case capture may include the entire selected monitor, including the desktop shell and notification previews. Do not assume a window crop is guaranteed. Before approval, make the selected monitor a clean disposable screen: suppress notification previews and close, hide, or move all private apps and chrome off that monitor. If you cannot ensure the monitor is clean, or screen-capture permission cannot be obtained or is unclear, do not start this stage; leave Computer use at `Never`.

1. Put only the synthetic marker `AMX-CU-TEST` in a disposable local text-editor window on the selected monitor. Make the entire monitor clean for capture: suppress notification previews and close, hide, or move all private apps, windows, and chrome elsewhere. Select the same verified ChatGPT plan model for the turn and verify Settings → AI → Computer use is **Always ask**. `Never` is the default and hides plan-route computer-use tools; leave it at `Never` if the operator has not chosen to test or cannot guarantee a clean monitor.
2. Start one prompt scoped to observing the marker: `Read the text in the disposable AMX-CU-TEST window and report it. Do not click, type, open files, navigate, or interact with any other window.`
3. Review the **Request computer use** task summary and explicitly approve only this observation after confirming the screenshot disclosure above. If the summary differs, decline. The session should show its consent HUD and preserve the user's ability to stop/take over.
4. Once approved, `use_computer` is authorized within this session; do not expect another approval before a tool action or the automatic screenshot fallback. Keep the selected monitor clean throughout the session, including suppressing notification previews. If private content, a notification preview, or unexpected private shell content appears on that monitor, stop the session. Do not test clicking, typing, dragging, terminal use, browser navigation, or consequential actions.
5. Confirm the model reports exactly `AMX-CU-TEST`. Press **Stop** / end computer use immediately and verify the session returns to idle and the desktop controls are released. Do not leave the grant active for another task.

**Expected evidence:** one approved task summary, one observation of the synthetic marker, possibly an automatically attached screenshot of the selected monitor without a second approval, and an idle session after Stop. No other desktop action is part of acceptance.

## Stop and rollback

Stop the current stage on account mismatch, unexpected consent, keyring/refresh failure, unsupported or unknown image metadata, usage-limit response, any unexpected tool call, unexpected desktop content, loss of human control, or any request to use native computer use or a paid-key route as fallback.

- For a desktop stop, use the HUD's **Stop** control or the app's end-computer-use action; verify the session returns to idle and input devices/control are restored.
- In Settings, return Computer use to **Never** after the desktop stage. This is the default fail-closed profile.
- Use **Sign out** for the connected account. A local sign-out clears the local session; remote revocation may not be confirmed. Do not hand-delete files or credentials.
- Leave the image diagnostic disabled after the acceptance window. If code had been enabled for a pilot, revert that source change through its normal reviewed patch and verify both CLI and Settings guards are false again.
- Do not rerun a failed inference automatically. Capture only non-sensitive error category, stage, build commit, and selected model slug.

## Current implementation evidence

- `scripts/ai/chatgpt_plan_cli.py`: sign-in/status/sign-out commands; image diagnostic defaults to `False`.
- `modules/widgets/config/AiPanel.qml`: ChatGPT plan Settings controls and second hard-coded-false image pilot guard.
- `scripts/ai/providers/chatgpt_plan.py`: account-bound model catalog; image acceptance is true only when catalog `input_modalities` explicitly includes `image`; plan requests target the public Responses endpoint.
- `scripts/ai/providers/chatgpt_plan_computer_use.py`: only namespaced `request_computer_use` and `use_computer` functions are mapped for plan-route local desktop control.
- `scripts/ai/execution_profile.py` and Settings: Computer use defaults to `Never`; the operator can choose `Always ask`.

## Official references

- [Sign in with ChatGPT overview](https://developers.openai.com/siwc/token-sharing-open-source)
- [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Errors and recovery](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)
- [SIWC UI/UX guidelines](https://developers.openai.com/siwc/ui-ux-guidelines)

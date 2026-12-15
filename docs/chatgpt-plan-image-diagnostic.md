# ChatGPT plan image-input diagnostic draft

## Documentation finding

The Sign in with ChatGPT [models and inference guide](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) says to use the selected account's catalog and select the returned `slug`. Its example keeps `slug` and `display_name`; it does not document an image-capability field or guarantee that a field such as `input_modalities` is present. The [preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) say text, image, and file inputs are supported when the selected model accepts them, without prescribing how an app discovers that per-model capability.

The [Images and vision guide](https://developers.openai.com/api/docs/guides/images-vision) documents Responses input as `input_text` plus `input_image`, including a `data:image/...;base64,...` URL. The plan flow still requires the public Responses endpoint, `store: false`, `stream: true`, and the selected account's OAuth access token.

## Draft behavior

Settings now shows an **Image input check** row. Its button says **Pilot disabled** and is disabled by default. The copy says that, if enabled and pressed, the check sends one generated test image using the selected ChatGPT plan and never sends a desktop screenshot. Startup, account/model route changes, and tool calls do not run the check.

The pilot is guarded by two hard-coded defaults: `PLAN_IMAGE_DIAGNOSTIC_PILOT_ENABLED = False` in the CLI and `planImageDiagnosticPilotEnabled: false` in Settings. The CLI command cannot resolve a token or call a transport while its flag is off. If a root-reviewed pilot later enables both guards, its only default transport is the existing `chatgpt_responses.Responses._post` client, which targets the public endpoint and rejects redirects; tests continue to inject a fake transport. There is no retry or replay.

The diagnostic requires an explicit command triggered by the UI click, a verified account scope, and an identity-specific token resolver. Before inference, the CLI looks up the account catalog using that same bearer token and accepts only a `visibility: "list"` `chatgpt_plan` model with the exact requested slug and matching `client_id` and `subject`. Empty, arbitrary, stale, or wrong-account slugs are rejected before the image inference transport is called. It:

1. Use the currently selected account identity and exact model slug, resolving the bearer token for that identity through the existing session broker.
2. After the catalog check passes, POST one small generated PNG with a fresh four-digit visual code to `https://api.openai.com/v1/responses`, with no tools, `store: false`, and `stream: true`.
3. Mark image input verified only if that same model returns the exact code visible only in the generated image. Transport errors, nonmatching output, or incomplete streams produce `not_verified`; they do not assert that the model is unsupported.
4. Keep only an in-memory verified result scoped to `(client_id, subject, model_slug, route)` for 15 minutes and clear it on account, model, route, sign-out, or expiry changes. A stale result is discarded if the user changes the selected model while the check is running.

No desktop screenshot, file, arbitrary action, other provider, API key, native computer-use tool, or hidden automatic check belongs in this diagnostic. The pilot is off, so the current UI does not send a request and users cannot run the check yet. Root review is required before enabling it and using plan inference for a diagnostic.

# ChatGPT plan image-input diagnostic draft

## Documentation finding

The Sign in with ChatGPT [models and inference guide](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) says to use the selected account's catalog and select the returned `slug`. Its example keeps `slug` and `display_name`; it does not document an image-capability field or guarantee that a field such as `input_modalities` is present. The [preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) say text, image, and file inputs are supported when the selected model accepts them, without prescribing how an app discovers that per-model capability.

The [Images and vision guide](https://developers.openai.com/api/docs/guides/images-vision) documents Responses input as `input_text` plus `input_image`, including a `data:image/...;base64,...` URL. The plan flow still requires the public Responses endpoint, `store: false`, `stream: true`, and the selected account's OAuth access token.

## Draft behavior

The adjacent `chatgpt_plan_image_diagnostic.py` module is not wired into the model picker, agent, or live HTTP client. It requires an explicit `user_initiated=True`, a verified account scope, an identity-specific token resolver, and an injected transport. Tests use a fake transport only.

If a root-reviewed UI later wires it, the diagnostic should:

1. Use the currently selected account identity and exact model slug, resolving the bearer token for that identity through the existing session broker.
2. POST one small generated PNG with a fresh four-digit visual code to `https://api.openai.com/v1/responses`, with no tools, `store: false`, and `stream: true`.
3. Mark image input verified only if that same model returns the exact code visible only in the generated image. Transport errors, nonmatching output, or incomplete streams produce `not_verified`; they do not assert that the model is unsupported.
4. Keep only an in-memory result scoped to `(client_id, subject, model_slug, route)` and clear it when any of those change.

No desktop screenshot, file, arbitrary action, other provider, API key, native computer-use tool, or hidden automatic check belongs in this diagnostic. This draft makes no network request and has no default transport. Wire it into a user-facing control only after review of the consent text and expected plan usage.

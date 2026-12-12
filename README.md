# codex-image-gen-engine

Shared Codex-based image generation engine for Garibong Labs pipelines.

## What it does
- Generates one image through Codex CLI using ChatGPT auth
- Copies the result into a requested output path
- Preserves original format by default
- Optionally downsizes output with `--max-size`
- Optionally converts/re-saves as JPEG with `--jpeg-quality`
- Optionally flattens alpha onto white for JPEG output with `--flatten-to-jpeg`
- Can auto-remove flat background edges for transparent asset workflows
- Writes backend/model metadata sidecars by default (`<filename>.meta.json`)

## Format policy
- **기본은 포맷 보존**이다.
- 엔진은 특별한 옵션이 없는 한 생성된 이미지의 원래 포맷을 유지한다.
- PNG/RGBA 같은 결과를 JPEG로 강제 변환하지 않는다.

## Blog / upload optimization policy
- **블로그/업로드용 경량화는 profile/옵션으로 처리**한다.
- 예를 들어 Daum 같은 파이프라인은 `--max-size`, `--jpeg-quality`, `--flatten-to-jpeg` 같은 옵션이나 profile 설정으로 경량화한다.
- 이런 업로드 최적화 정책은 엔진의 전역 기본값이 아니라 호출자 책임으로 분리한다.

## Main script
- `codex_cli_image_gen.py`

## Example
```bash
# generic usage: keep original format unless options request conversion
python3 codex_cli_image_gen.py \
  --prompt "editorial illustration of a shipping route map" \
  --filename ./out.png

# blog/upload profile style: downscale + flatten + JPEG
python3 codex_cli_image_gen.py \
  --prompt "editorial illustration of a shipping route map" \
  --filename ./out.jpg \
  --max-size 1280 \
  --jpeg-quality 85 \
  --flatten-to-jpeg
```

## Metadata
- By default the engine writes `<filename>.meta.json` next to the requested output.
- The metadata records the declared generation path used by this engine:
  - `generation.provider`: `openai-codex`
  - `generation.backend`: `codex-cli-built-in-image-generation`
  - `generation.modelLabel`: `gpt-image-2` by default
  - `generation.modelLabelSource`: `openai-codex-cli-official-docs` by default
  - `generation.modelConfidence`: `docs-backed-not-runtime-verified` by default
  - `generation.modelEvidenceUrl`: `https://developers.openai.com/codex/cli/features#image-generation` by default
- OpenAI Codex CLI official docs state that built-in image generation uses `gpt-image-2`.
- Codex CLI does not expose per-run structured provider/model telemetry here, so this is docs-backed rather than runtime-verified.
- Override labels with `CODEX_IMAGE_PROVIDER_LABEL`, `CODEX_IMAGE_BACKEND_LABEL`, `CODEX_IMAGE_MODEL_LABEL`, or `CODEX_IMAGE_MODEL_EVIDENCE_URL` only when you have a better source for the run.
- Use `--meta-json <path>` to choose another metadata path, or `--no-meta` to disable sidecar output.

## Notes
- Uses Codex CLI login state from `~/.codex/auth.json`
- Does not require `OPENAI_API_KEY`
- Intended as a reusable engine; prompt/style profiles should live separately under `profiles/`
- Engine default should stay neutral; pipeline-specific optimization (for example Daum blog JPEG slimming) should be expressed via profile/flags, not hardcoded as the global default.
- In short: **기본은 포맷 보존**, **블로그/업로드용 경량화는 profile/옵션으로**.

### Explicit image model backend (OpenClaw 2026.10.4)

The default remains the legacy Codex backend. `codex -m` and
`CODEX_IMAGE_MODEL_LABEL` do not select an image model. For actual selection:

```sh
python3 codex_cli_image_gen.py --backend openclaw-infer \
  --image-model openai/gpt-image-2.6-flare --quality medium \
  --prompt 'A single editorial scene without text' --filename /tmp/body.jpg \
  --size 1536x1024 --max-size 1280 --jpeg-quality 90 --flatten-to-jpeg
```

Only `openai/gpt-image-2.6-flare` and `openai/gpt-image-2.6-sunburst` are
accepted. `--reference-image PATH --reference-receipt PATH` switches to
`openclaw infer image edit --file SNAPSHOT`; the snapshot contains the exact
approved bytes. Credentials remain with OpenClaw (`--agent main`); this backend
never reads Codex auth. Conversion is limited to resizing and format conversion.

The installed CLI's `image-CNpAuh-9.mjs` forwards `modelOverride` into
`runtime-B5Vk7EEi.mjs`. In `runtime-shared-0B7S8h9l.mjs`,
`resolveCapabilityModelCandidates` returns `[override]` before configured and
automatic fallback candidates. `image-generation-provider-Dnv6lkDG.mjs` forwards
the requested image model into `tools[].model` on the managed OAuth Responses
transport (or the direct Image API request). The Responses *text* model can
retry internally on model-unavailable errors; that does not change the pinned
image tool model. No config mutation is needed.

JSON is a top-level envelope: `ok`, `capability`, `transport`, `provider`,
`model`, `attempts` (failed candidates), `outputs` (`path`, `size`, `mimeType`),
and `ignoredOverrides`. The wrapper rejects unexpected values, any failed
candidate, missing bytes, or a path outside its fresh exact
output target. Failed requests remove stale final output and receipt and write
failure metadata. Unknown backends are rejected by argparse.

#### Opt-in verified fitting

`--fit-size WIDTHxHEIGHT` requires `--backend openclaw-infer`. Each dimension
in `--size` and `--fit-size` must be between 1 and 4096. The fit dimensions must
stay within any enabled output caps. A zero `--max-size` or `--max-width`
disables that cap.

If the decoded raw dimensions equal `--size`, `ignoredOverrides` must be empty.
If they differ,
`ignoredOverrides` must contain exactly one entry with `key` equal to `size`
and `value` equal to the original `--size` string. Other ignored overrides
fail the request.

The requested size and the decoded raw image must each cover both fit dimensions
without upscaling. Fitting may crop at most one source pixel in total along the
axis that needs cropping. The wrapper checks the requested size before launching
the CLI.
For example, `--size 2048x1152 --fit-size 1280x720` can fit a decoded 1672×941
image to 1280×720 when the size warning matches. The wrapper verifies the
saved image and records `generation.geometry` with `fitSize`, `rawSize`, and
`outputSize`, together with the original request, CLI override evidence, and
pre-conversion SHA-256.

Repeated options fail before provider execution. For an unambiguous managed
invocation, the wrapper checks for path aliases, removes stale output and
receipt, and replaces stale metadata with failure evidence when metadata is
enabled. Conflicting backend, path, or metadata selectors and overlapping paths
are rejected before any artifact changes.

- **65** means a decoded image with verified matching evidence was too small
  or required too much cropping, and artifact cleanup and any enabled failure
  metadata write succeeded. A caller may make a bounded retry with the same
  request.
- **66** means a deterministic preflight or evidence rejection, such as
  incompatible options, fallback, contradictory warnings, missing or corrupt
  successful output, invalid saved-image proof, or a missing CLI binary. Local
  artifact failures also return 66, including path permissions, file copying,
  cleanup, and writing success or failure metadata or a receipt. The caller
  should stop.
- **1** means the OpenClaw CLI exited nonzero, timed out, or hit a temporary
  process launch failure (`EAGAIN`), with successful artifact cleanup and any
  enabled failure metadata write.
  Only `EAGAIN` is retryable at launch because retries can worsen memory or
  file descriptor exhaustion (`ENOMEM`, `EMFILE`, `ENFILE`).

Argument syntax errors are handled by argparse. The legacy invocation without
`--fit-size` retains its failure behavior and rejects ignored overrides.

Metadata separates `generation.requested` from `generation.result`. OpenClaw
can default the reported model to the requested candidate; this is observed CLI
result evidence, **not underlying model attestation**. Schema 3 reference receipts
record original path/SHA/byte count, submitted snapshot path, requested model,
CLI-reported provider/model, output hash, and unreviewed semantic status.
Snapshots are temporary and are removed after the request. No inner-tool
self-attestation or historical Codex receipt relabelling is performed.

Offline checks: `python3 -m unittest discover -s tests -q`.

## License

This project is licensed under the [MIT License](LICENSE).

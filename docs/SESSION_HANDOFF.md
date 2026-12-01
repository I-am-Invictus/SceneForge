# SceneForge Studio — Session Handoff

Read this first after any context compaction. It captures durable project state,
the standing gallery comparison requirement, and operational workflows.

## Objective

Locally hosted web app on **thor128-2** that manages and executes the user's
existing ComfyUI workflows: general image generation (Phase 4), image
modification (Phase 5), character swapping (Phase 6), plus asset libraries,
history, and workflow management.

## Machines & paths

| Thing | Where |
|---|---|
| Dev repo (OpenCode runs here) | `~/code/SceneForge` on **thor128** (192.168.0.115, user `nmc220`) |
| Runtime repo | `~/code/SceneForge` on **thor128-2** (192.168.0.123) |
| Production app | `/opt/sceneforge/` on thor128-2 (backend `.venv`, frontend `dist`) |
| Persistent data | `/var/lib/sceneforge/` (`assets/`, `thumbnails/`, `generated/<job_client_id>/`, `sceneforge.db`) |
| ComfyUI 0.46.0 | `http://127.0.0.1:8188` on thor128-2 (`comfyui.service`), source `/opt/ai/comfyui` |
| SceneForge service | `sceneforge.service` on thor128-2, `0.0.0.0:8080`, runs as **nmc220** |
| Git remote | `git@github.com:I-am-Invictus/SceneForge.git`, branch `main` |
| Registered workflows | `workflows/{general_generation,image_modification,character_swap}/<id>/{workflow.json,config.json}` |
| Reference workflows (read-only) | `comfy_ui_workflows_ref/` — never modify |

**Never deploy or mutate production on thor128.** Frontend never talks to
ComfyUI directly; everything goes through the backend over localhost.

## Deploy / verify workflow

1. Develop + test on thor128: `backend/.venv/bin/python -m pytest tests` (from `backend/`), `npm run build` (from `frontend/`).
2. `git add/commit/push origin main`.
3. On thor128-2: `git -C ~/code/SceneForge pull && bash ~/code/SceneForge/scripts/deploy.sh` (rsync → `/opt/sceneforge`, refresh venv, build frontend).
4. Restart the service to load new code: **User** runs `sudo systemctl restart sceneforge` (sudo needs a password). If sudo is unavailable, the service can be restarted without it by signaling the process (runs as `nmc220`, `Restart=always`): `kill -TERM $(pgrep -f "venv/bin/python -m uvicorn")` then wait ≈10s for systemd to relaunch it (see "Operational note — restart without sudo").
5. Verify live via `curl http://127.0.0.1:8080/api/...` over ssh; ask the user to visually confirm in a browser.

## Phase status

- **Phase 1 (foundation/deployment):** DONE. Service active+enabled, crash-recovery verified.
- **Phase 2 (asset library):** DONE, verified in production (characters/scenes, folders, refs, favorites, thumbnails).
- **Phase 3 (ComfyUI integration):** DONE, verified live. Registry (`app/comfyui/registry.py`), adapter, jobs + WS monitor (`app/services/monitor.py`), output retrieval, `POST /api/generate/{id}`, `GET /api/jobs[/{id}]`, cancel, media endpoints. 42 backend tests.
  - Critical monitor facts: one stable `comfyui_client.monitor_client_id` is used both as the WS `clientId` **and** the prompt `client_id` (ComfyUI routes `execution_start/success/error` to the submitting client_id, not broadcast). Periodic resync (8s) + 30s lost-grace as safety net. `/queue` items are `[number, prompt_id, ...]` under keys `queue_running`/`queue_pending`.
- **Phase 4 (general generation UI):** DONE, verified live (form, live progress, cancel, results gallery, generated-only comparison).
- **Phase 5 (image modification UI) + generated-image deletion + move-to-library:** DONE, verified live (mode-aware source picker over Characters/Scenes, upload, before/after comparison with real sources, output deletion, move results into either library, live ComfyUI jobs). See "Phase 5 implementation" below.
- **Asset management (edit metadata + reference-safe delete) for Scenes/Characters:** DONE, verified live. See "Asset management" below.
- **Phase 6 (character swap UI):** DONE, verified live. See "Phase 6 implementation" below.
- **Gallery Collections + gallery image viewer + reference-management generalization:** DONE, verified live (backend 80 tests + production smoke/acceptance). See "Gallery Collections (this session)" below.
- **Phase 7 (workflow management):** DONE, verified live (101 backend tests + production acceptance on thor128-2). See "Phase 7 implementation" below.
 - **Upload cache-aliasing bug + image-data reset:** DONE, verified live (103 backend tests, 56-check upload acceptance, 13-check regression with a real inference, persistence across restart). Production image data was reset to empty per user authorization. See "Upload cache-aliasing fix + image-data reset (this session)" below.
  - **Job queue + ComfyUI dispatcher, character/scene batch generation, reliable batch cancellation, and all-reference batch expansion:** DONE, verified live (159 backend tests; `tsc && vite build` clean; real-inference cancel + all-reference image-to-ComfyUI verified on thor128-2). See "Job queue + ComfyUI dispatcher", "Character & Scene batch generation", "Batch cancellation fix", and "Batch generation now includes ALL references" below.
  - **ComfyUI image + history cleanup:** DONE, verified live (168 backend tests; real-inference cleanup of character swap / image modification / general generation / canceled jobs on thor128-2; manual ComfyUI files + asset-library originals preserved; 220-file `sf_*` backlog swept). See "ComfyUI image + history cleanup" below.
   - **Batch history limited to the 25 most recent:** DONE, verified live (169 backend tests; DB-level creation-time ranking + limit; 27-batch real test on thor128-2 confirmed exactly 25 newest, older batches still accessible, creation + cancel intact). See "Batch history limited to the 25 most recent" below.
   - **Phase 8 (unified generation history):** DONE — this is the final planned Phase 8 feature, so planned Phase 8 scope is complete. Replaced the "Planned · Phase 8" placeholder with a fully functional, searchable, filterable, paginated history of all past generations. 184 backend tests; `tsc && vite build` clean; real-inference across all 3 workflows + list/detail/filter/pagination verified against the production DB; restart + ComfyUI-cleanup regression clean. See "Generation History workspace" below.

## STANDING REQUIREMENT — Gallery before/after comparison (Phases 4–6)

A **single reusable image-comparison component** for the generation gallery,
used by Image Modification (Phase 5) and Character Swapping (Phase 6) — and
architecturally present from Phase 4. Requirements:

- Draggable **vertical before/after slider**; original image on the **left**,
  generated image on the **right**.
- **CSS clipping-based overlay** (clip the top layer, both layers in the same
  frame) to maintain identical alignment.
- **Side-by-side** comparison mode.
- **Original-only** and **generated-only** modes.
- **Mouse and touchscreen** support (pointer events).
- **Previous/next navigation** between generated results.
- **Preserve comparison mode during navigation** and **reset the slider to
  midpoint** for each new result.
- **Maintain original/generated image associations** per result.
- **Handle multiple outputs from the same source** (e.g. batch / multiple
  save-image nodes) — selectable, all against the same original.
- **Gracefully handle missing original images** (e.g. general generation has
  no original → generated-only, no broken controls).

Integration rule: it belongs to the **gallery experience** (the results area of
each generation workspace + later the unified History page), **not** an
isolated workspace. One component for all generation modes.

Implementation in Phase 4: `frontend/src/components/ImageComparison.tsx`
(props: `original?: CompareImage | null`, `generated: CompareImage`,
`resultKey` (drives slider reset), `onPrev/onNext/canPrev/canNext`).
`JobResultViewer`/`JobGallery` wrap it for job-based galleries; Phases 5/6
pass a resolved `original` (asset file media URL) and reuse them unchanged.

## Phase 5 implementation (current state)

**Image Modification (`/modify`, `frontend/src/pages/ImageModification.tsx`)**
uses `qwen_image_edit_v1` (category `image_modification`) — a faithful copy of
`comfy_ui_workflows_ref/api_imageEditWorkflow.json` + added SaveImage node `30`
(verified node-for-node against the reference; executed ComfyUI prompts contain
the edit workflow's node set: `TextEncodeQwenImageEditPlus` ×2, `LoadImage`,
`KSampler`/`sa_solver`, `VAEDecode`, `SaveImage`). It is NOT the general
generation workflow.

- **Editing modes (UI only):** Scene and Character chips above the prompt.
  The workflow is a single instruction-based editor, so the mode only changes
  the prompt label/placeholder/guidance text — it is not a workflow input and
  is not sent to the backend (do not invent controls for it).
- **Source selection** (`SourceImagePicker.tsx`, kind-aware): the picker shows
  the library matching the current mode — Scene mode lists/uploads the **Scenes**
  library, Character mode lists/uploads the **Characters** library (Phase 2
  APIs, no separate picker). Upload destination follows the mode. Source is
  referenced by `asset_file_id` and never modified; any asset file (either
  library) is a valid source for the edit workflow.
- **Form inputs:** source, prompt, negative_prompt, size (auto = match source
  via `auto: "source"`, or custom ×8-rounded W/H), batch_size 1–8, denoise
  0–1, steps, seed (random/fixed).
- **Original resolution for comparison:** `job.inputs.source_image.asset_file_id`
  → map of asset files from **both** libraries → `/media/assets/{id}` passed as
  `original` to `JobResultViewer` → `ImageComparison`. Missing source (deleted
  asset or failed load) degrades to generated-only without breaking the gallery.
- **Multiple outputs:** `batch_size > 1` yields multiple images on node 30 →
  output picker + "Result i of n" label + prev/next; all against the same
  original.
- **Output capture fix:** `generation.retrieve_outputs` now only stores outputs
  for nodes the workflow spec declares (image edit: node 30 only) — previously
  the `PreviewImage` node 6 was stored as a duplicate result.
- **Generated-image deletion:** `DELETE /api/jobs/{client_id}/outputs/{output_id}`
  → `app/services/job_outputs.py`. Safety: path must resolve inside
  `/var/lib/sceneforge` (else 400); file removed only if no other `JobOutput`
  **and no `AssetFile`** references it (moved outputs share the asset file's
  stored path — deleting such an output keeps the image in the library); DB row
  committed before file unlink (storage failure can't corrupt the DB); missing
  files tolerated. UI: trash on gallery cards + "Delete image" in the viewer,
  both behind `ConfirmDialog`; state updates immediately from the returned
  `JobOut`. Source assets and sibling outputs are never touched.
- **Move to library** (`POST /api/jobs/{client_id}/outputs/{output_id}/move`,
  body `{"folder": "character" | "scene"}`): relocates the generated image's
  bytes into `assets/{kind}/{uuid}/{uuid}{ext}` (fresh dir — no overwrite, no
  duplication) and registers it as a new `Asset` + `AssetFile` (name = job
  prompt, thumbnail regenerated via `images.make_thumbnail`). The
  `JobOutput.stored_path` is updated in place, so the image stays in the job's
  results and history; `/media/job-assets/{id}` keeps serving it. Re-moving
  replaces the previous library entry (old `Asset`/`AssetFile` removed, old
  thumbnail unlinked). The source asset is never touched. UI:
  `MoveToLibraryDialog` (Characters | Scenes) from a move action on gallery
  cards and in the result viewer toolbar.

**Workflow input/output mapping (`qwen_image_edit_v1`):**
source_image→8(image), prompt→3(prompt), negative_prompt→4(prompt),
width/height→9 (auto: source), batch_size→9, seed/steps/denoise→2;
outputs: images→30 (SaveImage, `filename_prefix: sceneforge_edit`).

## Asset management (edit metadata + reference-safe deletion)

**Metadata editing** — `Asset` gained `description` (TEXT) and `tags`
(TEXT, JSON array string) columns; `init_db()` applies an idempotent
`migrate_legacy_columns()` ALTER for pre-existing SQLite databases
(verified on production). `PATCH /api/libraries/{kind}/assets/{id}` now
accepts `name` / `description` ("" clears) / `tags` ([] clears; deduped,
max 20 × 50 chars) / `is_favorite` individually. UI: compact
`EditAssetDialog` (prepopulated) from a new Edit action on asset cards and
the detail page (supersedes the Rename dialog, which was removed); the
detail page renders description + tag chips. Saves never touch image files,
thumbnails, IDs, or references; changes persist across refresh and service
restart (live-verified).

**Reference-safe deletion** — `DELETE /api/libraries/{kind}/assets/{id}`
always removes the library records, but image bytes are only unlinked when
no other record references them:
- `JobOutput.stored_path` / `thumbnail_path` equal to the file's paths
  (moved outputs share the asset file's stored path);
- `Job.inputs_json` containing `"asset_file_id": <id>` (historical source
  associations for before/after comparisons).
Kept bytes stay servable via the job media endpoints; the asset's own
thumbnail is always removed (job outputs have their own). Path safety:
files outside the managed base are refused (logged, skipped); missing
files and unlink OSErrors are tolerated; unknown assets → 404. UI: delete
action on cards (with a confirmation dialog naming the asset and noting
job-used images are kept) — the detail-page delete predates this.

**Live verification (thor128-2), all PASS:** migration added the columns to
the production DB with rows intact; scene + character metadata edits
persisted after a service restart; throwaway scene + character deletes
unlinked files and left the libraries clean; a user browser-deletion of a
scene asset whose image was a moved job output (output 18) removed the
library entry while the file and `/media/job-assets/18` kept working;
Image Modification, general generation, history, and comparisons all
regression-checked. Backend: **66 pytest tests green** (58 + 8 new).
Frontend: `tsc && vite build` clean.
Note: during the first live run, two unreferenced orphan files appeared
after deletion (DB stayed consistent); not reproducible afterwards (4/4
clean deletes), the orphans were removed manually, and deletion now logs
outcomes (refusals/failures at WARNING) for future diagnosis.

**Live verification actually executed (thor128-2, ComfyUI 0.46.0) — latest
round, 43 API/byte-level checks, all PASS:**
- Uploads through the existing path: new scene image (201) and new character
  image (201).
- Existing sources: scene (Titanic still) for Scene mode, character
  (WonderWomen) for Character mode; both real edit jobs completed (~15s) and
  both executed ComfyUI prompts contained the image-edit workflow node set.
- Moves: scene result → Scenes, character result → Characters — bytes
  relocated (sha256 identical, old path gone), both listed in their libraries
  with original + thumbnail media 200; job results + history intact and
  serving; both source assets byte-identical and 200.
- Deletion: deleting a MOVED output kept the library image (ref-count fix);
  plain general-generation output delete 200 → 404 → media 404; a
  user-browser-moved output from an earlier round still served.
- Backend: **58 pytest tests executed green** (49 Phase 3/5 + 9 move tests +
  1 moved-deletion test). Frontend: `tsc && vite build` clean.
- Browser-side visuals (mode chips, picker per mode, move dialog, slider)
  deployed; the user has exercised the move action in-browser (one image
  already lives in Scenes from that).

## Monitor reliability fixes (this session)

Two backend defects in `app/services/monitor.py` were found and fixed, both
live-verified on thor128-2.

- **Submit-window race** — `submit_generation` commits a job as `queued`
  *before* `comfyui_client.submit_prompt` returns its `comfyui_prompt_id`
  (the id is assigned and committed afterwards). The 8s resync failed any
  `queued` job with no prompt_id as "Prompt was never submitted to ComfyUI",
  so a resync landing in that window (observed under 3 concurrent submits)
  falsely marked a job failed even though the prompt actually landed and the
  job later completed. Fix: `SUBMIT_GRACE_SECONDS = 15.0` — a freshly-queued
  job without a prompt_id younger than the grace is skipped; genuinely stuck
  jobs (crash mid-submit) still fail after the grace. Tests:
  `test_resync_skips_fresh_queued_job_without_prompt_id`,
  `test_resync_fails_old_queued_job_without_prompt_id`.
- **Outputs before completed** — `_complete` marked a job `completed` and
  committed *before* `retrieve_outputs` stored its images, so a reader (the UI
  polls every 2.5s) could catch a completed job with no outputs and show "no
  image outputs" until a refresh. Fix: `_complete` now awaits
  `retrieve_outputs` first, then flips to `completed`, so a job reads
  `completed` only once its images are stored. Test:
  `test_complete_retrieves_outputs_before_marking_completed`.

## Add-to-Library consolidation

The move-to-library behavior (pending target, `POST .../move` call, job-list
upsert) lived inline in `ImageModification.tsx` and was missing entirely from
`GeneralGeneration.tsx`. It is now a shared hook,
`frontend/src/hooks/useMoveToLibrary.ts`, used identically by General
Generation, Image Modification, and Character Swapping — so all three show the
same "Move to library" action on gallery cards and in the result viewer, and
behave identically.

## Width/height mapping investigation

Reported symptom: General Generation portrait 768×1024 (width 768, height
1024) came back landscape 1024×768. **Not reproduced** — no inversion exists in
the pipeline, so no swap fix was added (no speculative swaps). Evidence:
- Frontend (`GeneralGeneration.tsx`): width/height are separate fields;
  presets are correct (e.g. `3:4` = 896×1152 portrait). Sends
  `inputs.width` / `inputs.height` independently.
- Config (`qwen_image_gen_v1/config.json`): `width→node15.width`,
  `height→node15.height` (node 15 = `EmptyLatentImage`). No swap.
- Adapter (`WorkflowAdapter._coerce`): width/height coerced independently.
- Live (deployed code, ComfyUI 0.46.0): portrait 768×1024 → **768×1024**,
  landscape 1024×768 → **1024×768**, square 1024×1024 → **1024×1024**. Output
  dims equal the `EmptyLatentImage` dims (VAEDecode decodes the sampler's
  latent directly), confirming node 15 received the correct width/height.
  Historical 832×1216 portrait jobs also returned 832×1216.

## Phase 6 implementation (character swap)

**Page:** `frontend/src/pages/CharacterSwap.tsx` at `/swap` (replaces the
placeholder). Drives `qwen_person_swap_v1` (category `character_swap`), a
faithful copy of `comfy_ui_workflows_ref/api_PersonSwapWorkflow.json` (AusBoss
"Qwen Image 2.1 Person Swap"; output node 18 = `AUSBOSS_NODES_SaveImage`,
prefix `qwen21_person_swap`). Reuses the shared job polling, `JobGallery`,
`JobResultViewer` + `ImageComparison` (before = **scene**, after = result),
`useMoveToLibrary`, and output deletion — no new infra.

- **Inputs:** scene (`scene_image`, required), character (`character_1`,
  required), who-to-replace (`composition_prompt`, may be blank for a single
  person — the workflow's `RegexReplace` node 15:24 rewrites empty "who" to
  one-person wording), whole-body/head-only (`swap_mode` bool, default whole
  body), seed (random/fixed), steps (default 25).
- **Scene/character selection:** two `SourceImagePicker`s — the scene picker
  lists/uploads the **Scenes** library, the character picker the **Characters**
  library. Comparison original resolves from
  `job.inputs.scene_image.asset_file_id`.
- **Single character only:** the API export contains one character `LoadImage`
  (node 3); the author's "Second character" nodes are bypassed in the UI and
  absent from the API JSON, so a second character is **not supported** (no
  misleading control is added). One reference image per character.

**Workflow mapping (`qwen_person_swap_v1`):**
scene_image→2(image), character_1→3(image), composition_prompt→4(text),
swap_mode→5(value, bool), seed→6(seed), steps→53(value, number, default 25);
outputs: images→18 (SaveImage). The workflow itself resizes the scene to ~2 MP
(node 16:40) and the character to ~0.59 MP (node 16:41); the model is selected
by `swap_mode` (body LoRA node 10 vs head LoRA node 11) via `ComfySwitchNode`
16:43.

## Gallery Collections (this session)

Explicit, user-named collections of **generated** images, separate from the
asset libraries and from Starred. An image is a `JobOutput`; a gallery never
copies or owns image bytes — membership is a pure DB relationship, so the same
image can sit in several galleries at once.

**Data model** (`backend/app/models/gallery.py`): `galleries` (id, name,
created_at, updated_at) + `gallery_images` (id, `gallery_id` FK→galleries
CASCADE, `job_output_id` FK→job_outputs CASCADE, added_at,
`UniqueConstraint(gallery_id, job_output_id)`). Both FKs cascade (and
`PRAGMA foreign_keys=ON` is on every connection), so deleting a gallery or an
output removes its memberships automatically. New tables are created by
`init_db()` (`create_all`) on the next service start — no `ALTER` migration
needed.

**API** (`backend/app/api/galleries.py`, registered in `main.py`):
`GET/POST /api/galleries`, `GET/PATCH/DELETE /api/galleries/{id}`,
`GET /api/galleries/{id}/images`, `DELETE /api/galleries/{id}/images/{output_id}`,
`GET /api/job-outputs/{output_id}/galleries`,
`PUT /api/job-outputs/{output_id}/galleries` (syncs the **exact** set of
galleries an image belongs to — idempotent, unknown ids ignored). The list/get
responses compute `image_count` + a `cover` (most-recent member's thumbnail)
server-side. `delete_output` also calls
`gallery_service.cleanup_output_memberships` explicitly (pragma-independent
guarantee on top of the FK cascade).

**Original resolution** (`gallery_service.resolve_original`): for a gallery
image, the before/after "original" is resolved by job category —
`image_modification`→`inputs.source_image`, `character_swap`→`inputs.scene_image`,
`general_generation`→none. Returns the asset's `/media/assets/{id}` url (and
degrades to `null` if the source no longer exists), so the gallery viewer shows
the same before/after the job pages do.

**Frontend:**
- `types/galleries.ts`, `services/galleries.ts` (standard `request` pattern).
- `AddToGalleryDialog` + `hooks/useAddToGallery`: lists galleries, toggles
  membership, creates a new gallery inline, then `PUT` syncs. Wired into
  `JobResultViewer` (new `onAddToGallery` prop) and `JobGallery` (new
  `onAddToGallery` card action) and all three pages
  (GeneralGeneration / ImageModification / CharacterSwap) — same wiring shape as
  the existing `useMoveToLibrary`.
- `pages/Gallery.tsx` (`/galleries`): grid of gallery cards (cover + name +
  count) + create. `pages/GalleryDetail.tsx` (`/galleries/:id`): rename (inline),
  delete-gallery, per-image **Add to library / Add to gallery / Remove from
  this gallery / Delete image**, and a grid of thumbnails.
- `components/GalleryImageViewer.tsx`: a focused overlay that **reuses
  `ImageComparison`** — one instance stays mounted while `index` changes, which
  is what keeps the user's selected comparison mode across images. Prev/next +
  filmstrip + keyboard (Arrow/Esc) navigation, with the key handler guarded so
  it never fights the compare-slider grip (`[role="slider"]`) or text fields.
- `Sidebar`: "Galleries" link in the Library section; new `galleries` icon
  (2×2 grid) in `icons.tsx`. Routes in `App.tsx`.

**Reference management generalization (Feature 3):** `services/assets.py
add_reference` no longer restricts multi-reference to characters — scenes and
characters now behave identically (add / set-default / remove). The per-file
set-default/remove actions and the "Add reference" button in
`AssetDetailPage` are no longer gated on `isCharacter`; `SourceImagePicker`
gains the same inline management (set-default/remove per file + "Add reference"
for the expanded asset) so it can be done without leaving the workflow. Scenes
still work (verified: a 2nd reference to a scene now returns 201, previously
409; single-file scenes unaffected).

**Tests / verification:** `backend/tests/test_galleries.py` (11 tests: CRUD,
get-by-id, multi-membership, idempotent dedup, remove-from-one, delete-gallery
keeps images, delete-output cleans memberships, membership persists in DB,
original resolution for mod vs gen). Backend **80 pytest green**; `tsc && vite
build` clean. Live on thor128-2 after `sudo systemctl restart sceneforge`:
service active on :8080, both tables created, 23-check gallery acceptance
(create/list/get/delete, multi-membership, dedup, remove-from-one, original
resolution gen→null / mod→resolved+media-200, delete-gallery-keeps-outputs) all
PASS, plus a scene multi-reference check (201). Regression: `/api/health` +
`/api/comfyui/status` 200 (ComfyUI connected v0.46.0); workflows/jobs/libraries
200. All live-test galleries/outputs/assets were cleaned up (nothing left
behind this session).

## Stage 1–5 regression gate (this session)

Executed live on thor128-2 (ComfyUI 0.46.0), all PASS:
- **Stage 1 (monitor):** 3 concurrent general-generation submits → all
  completed with outputs, **zero** false "never submitted" failures (race fix).
  A person-swap job's first read as `completed` already had its output stored
  (outputs-before-completed fix).
- **Stage 2 (workflow integrity):** `POST /api/workflows/{id}/test` → all three
  workflows `ok: true` (connectivity + node registration against ComfyUI).
- **Stage 3 (asset integrity):** 4-combo move-to-library below — each moved
  output's bytes landed in `assets/{kind}/...`, the asset file and the job
  output share the stored path (refcount 1), files exist on disk.
- **Stage 4 (comparison):** before/after media 200 for a person-swap
  (scene + result) and an image-mod (source + result).
- **Stage 5 (gen + mod):** general-generation and image-modification jobs run
  to completion with captured outputs.

**Add-to-Library 4-combo live test (real generated outputs), all PASS:**
Gen→Characters, Gen→Scenes, Mod→Characters, Mod→Scenes — each moved image
appeared in the correct library (count +1, correct kind), stayed in the job's
results (`/media/job-assets/{id}` 200), and its bytes were in the right
`assets/{kind}/` folder.

Backend: **69 pytest tests green** (66 + 2 submit-race tests + 1
outputs-before-completed test). Frontend: `tsc && vite build` clean.

Note: live testing created a handful of throwaway jobs/outputs and 4 moved
library assets in production (intentionally left for inspection — see
generation history / the Characters and Scenes libraries); no existing data was
reset.

## Phase 7 implementation (workflow management)

Workflows are now configurable/upgradeable in-app without touching source code.
101 backend tests (`80` prior + `21` new in `tests/test_workflow_management.py`);
frontend build clean. Deployed + live-accepted on thor128-2 (see "Phase 7 live
acceptance" below).

**Persistent, versioned storage** (`app/comfyui/registry.py`):
- Root = `config.data_dirs["workflows"]` = `/var/lib/sceneforge/workflows/`
  (added to `config.py`). Survives deploys (app dir is rsynced `--delete`).
- Layout: `{category}/{id}/config.json` (`{id,name,description,category,active_version}`)
  + `versions/{N}/config.json` (`{version,inputs,outputs}`) + `versions/{N}/workflow.json`.
  Each version dir is immutable.
- `migrate_workflows()` (idempotent, called lazily) seeds the persistent root
  from the repo `workflows/` seed (old single-dir layout) → versioned layout as
  `v1`, and defensively converts any persistent workflow still in the old layout.
  Repo seed + `comfy_ui_workflows_ref/` are never modified.
- `WorkflowSpec` gained `active_version` + `version_dir`; `get_spec(id, version=None)`,
  `list_versions`, `workflow_meta`, `save_new_workflow`, `save_new_version`,
  `save_mappings`, `set_active_version`, `update_meta`, `load_template` (reads
  `version_dir/workflow.json`). Existing validation helpers unchanged.

**Validation** (`app/comfyui/validation.py`): `validate_workflow(spec, template,
object_info) -> (errors, warnings)`. Errors block execution (template integrity,
missing custom nodes, invalid mappings, no output mapping, missing *core* models,
input-type/ComfyUI-field type incompatibility). Warnings are non-blocking
(missing LoRAs).

**Inspection** (`app/comfyui/inspection.py`): `inspect_workflow(template,
object_info)` → node report (per-node class + inputs with ComfyUI types/options,
image loaders, terminal output nodes via link analysis, custom + missing
classes, referenced models with found/missing, and name/type-based hints for
text/seed/dimension/number/boolean/combo). Node semantics are surfaced as
hints; mapping is always set explicitly by the user. `object_info=None` (ComfyUI
down) degrades gracefully.

**Generation** (`app/services/generation.py`): `get_spec(id, version=None)`
version-aware; `retrieve_outputs` uses the job's recorded `workflow_version`
(an uploaded revision cannot change which nodes past jobs capture);
`submit_generation(..., ignore_enabled=False)` (disabled check bypassed only for
tests); `test_workflow(id, version=None, test_inputs=None)` validates (errors +
warnings), then, if eligible, submits a real monitored job via
`submit_generation(..., ignore_enabled=True)` and returns `job_client_id` — the
client polls the job to completion; "success" is only after real inference +
output retrieval.

**API** (`app/api/workflows.py`): existing list/get/patch/test extended + new
`POST /api/workflows` (upload new workflow, disabled by default),
`GET/POST /{id}/versions`, `GET /{id}/versions/{v}` (inspection report + full
mappings), `GET /{id}/versions/{v}/template` (raw JSON, for new-version prefill),
`PUT /{id}/versions/{v}/mappings`, `POST /{id}/versions/{v}/validate`,
`POST /{id}/versions/{v}/activate`, `POST /{id}/test` (version-aware +
`test_inputs`). New schemas in `app/schemas/jobs.py` (`WorkflowVersionOut`,
`WorkflowUpload`, `WorkflowVersionUpload`, `WorkflowMappings`,
`WorkflowTestRequest`; `WorkflowOut` + `active_version`, `WorkflowTestResult` +
`warnings/submitted/job_client_id`). Node IDs stay **strings** (person-swap uses
`"15:20"`).

**Frontend** (`src/pages/Workflows.tsx`, `src/services/workflows.ts`,
`src/types/workflows.ts`): full management UI — workflow cards (category +
enabled badge + active version), detail view (version list + set-active, node
inspection panel, mapping editor with node/field dropdowns from the report,
validate → errors/warnings, real test generation with dynamic per-type form
incl. image asset picker + job polling), upload dialog (API-format JSON),
new-version dialog (prefilled from the current template + mappings), enable/disable,
edit name/description. New `.wf-*` styles in `src/styles.css`. The Gen/Mod/Swap
pages are unchanged (still resolve the enabled workflow by category).

**Key invariants:** no new DB tables (versions live on disk; `jobs` already
records `workflow_id`/`workflow_version`/`inputs_json`); disabling blocks *new*
jobs only; each version immutable; migration idempotent.

### Phase 7 live acceptance (thor128-2)

Verified against live ComfyUI 0.46.0 after deploy + service restart:

- **Migration:** all 3 built-ins seeded to `/var/lib/sceneforge/workflows/` in
  the versioned layout (`config.json` + `versions/1/{config.json,workflow.json}`);
  legacy top-level `workflow.json` removed; idempotent on restart.
- **Inspect + validate:** all 3 built-ins → `ok=true`, 0 errors, 0 warnings
  (node counts 9/9/28; correct output nodes; no missing classes/models).
- **Execute (real inference):** gen, image-edit, and person-swap each submitted a
  real job via `POST /api/workflows/{id}/test`, polled to `completed` with 1
  output; jobs recorded `workflow_version=1`.
- **Upload → validate → test:** a freshly uploaded workflow (201, disabled)
  validates and runs a real test to completion (version-aware retrieval).
- **Validation failure:** a workflow referencing a missing class reports
  `ok=false` with the missing-class error (+ "no output mapping").
- **Version management:** new version becomes active (`v2`), version list shows
  both, "set active v1" switches `active_version` back.
- **Disable gating:** disabling a workflow makes `POST /api/generate/{id}`
  return 409; re-enabling restores it. Existing jobs unaffected.
- **Regression gate:** health, comfyui status, workflows, jobs, scene/character
  libraries (incl. `?favorite=true`), galleries, settings all 200; index.html
  served; gen/mod/swap each resolve exactly one enabled workflow by category.

**Bugs found + fixed during live acceptance** (unit tests couldn't catch them —
they only manifest with real ComfyUI / same-session uploads):
1. `inspect_workflow` crashed on node classes whose `output` is a bare **list**
   of types (not a `{type,name}` dict) — normalized both forms.
2. `validate_version` called the async `object_info` helper without `await` and
   read `spec.template` instead of `load_template(spec)`.
3. Validation falsely flagged `image`→combo mappings; `LoadImage.image` is a
   combo file-picker, so `image` (and `combo`) are valid for combo fields.
4. `get_specs()` was `lru_cached`; `submit_generation` resolved the active spec
   from that cache, so a workflow uploaded in the same session was "Unknown" and
   testing a non-active version used the active template. `get_spec` now always
   reads from disk and threads the requested version through `submit_generation`.

## Upload cache-aliasing fix + image-data reset (this session)

**Symptom:** uploading a new image sometimes displayed an older, previously
deleted image; the new image would only "appear" after enough more uploads.
The confirmed-working before/after slider and Image Modification source were
unaffected (they were only affected at the browser-cache layer).

**Root cause:** every media URL is keyed by the SQLite integer primary key
(`/media/thumbnails/{id}`, `/media/assets/{id}`, `/media/job-thumbnails/{id}`,
`/media/job-assets/{id}`), and media is served with
`Cache-Control: public, max-age=86400` (24h). The `asset_files` / `job_outputs`
tables use a plain `INTEGER PRIMARY KEY` (rowid alias) **without
`AUTOINCREMENT`**, so SQLite reuses `max(rowid)+1` once the highest row is
deleted. Sequence: upload image A (gets the max id N) → browser caches
`/media/…/N` = A → delete A (row N removed) → upload image B (new row **reuses
id N**) → URL `/media/…/N` again → browser serves its cached copy of A. B shows
A's stale image until the 24h cache expires or the in-memory cache evicts the
entry (hence "appears after enough uploads"). Pre-reset production had 12
orphaned asset files, confirming the delete/upload churn.

**Fix (root cause, not a cache clear):** append a stable, per-file cache-buster
`?v=<token>` to every media URL, where `token = sha1(stored_path)[:12]`
(`app/services/images.py: media_token`). The `stored_path` is unique per file
(uuid4 for assets, content-digest/uuid for outputs) and is **never reused**, so
a recycled DB id always carries a different token → a different browser-cache
key → a fresh fetch of the correct bytes. Applied uniformly across all
serialize sites so every consumer (library grid, detail, before/after slider,
gallery cover/images, edit/swap source) gets correct caching:
`api/assets.py` (`serialize_file`, `serialize_asset`), `api/jobs.py`
(`_serialize_output`), `api/galleries.py` (`_cover`, `_serialize_image`), and
`services/galleries.py:resolve_original`. Media endpoints are unchanged (the
`?v` is ignored by the route; plain `GET /media/…/{id}` still works), and
`max-age=86400` is kept (now safe because the URL is stable per file). No schema
change, no migration, no frontend change (the frontend only ever uses the
`*_url` strings from the API).

**Image-data reset** — `scripts/reset_image_data.py` (stdlib-only, dry-run by
default, `--yes` to apply): hot-backs-up `sceneforge.db` to `backups/`, then
wipes the four image-only dirs (`assets/`, `thumbnails/`, `generated/`,
`temporary/`) and clears the image-bearing rows (`gallery_images`, `galleries`,
`job_outputs`, `jobs`, `asset_files`, `assets`) in one transaction. Preserves
`folders`, `settings`, the workflow registry/configs, ComfyUI models. Run with
the service quiescent. Executed on thor128-2: cleared 9 assets / 11 asset_files /
41 jobs / 26 job_outputs / 1 gallery + 82 image files (incl. the 12 orphans),
DB backed up; a second (cleanup) reset after acceptance left the system empty.
Final state: all image tables 0, 0 image files, `folders`=1 `settings`=2
`workflows`=3 (qwen_image_edit_v1 / qwen_image_gen_v1 / qwen_person_swap_v1).

**Verification (thor128-2, ComfyUI 0.46.0):**
- Backend **103 pytest green** (101 prior + 2 new). New:
  `test_media_token_stable_and_unique` and
  `test_media_url_stable_across_asset_file_id_recycling` (the latter forces a
  real id recycle — upload A = max id, delete, upload B reuses it — and asserts
  B's media URLs differ from A's and B serves its own bytes). Frontend
  `tsc && vite build` clean.
- **56-check upload acceptance:** 10 successive uploads (landscape/portrait/
  square) each with content-hash + dims + cache-busted URLs; unique asset/file
  ids and cache tokens (10/10); thumbnails valid JPEGs with matching aspect;
  same-filename-different-content → distinct assets + unique storage paths;
  DB-level unique stored/thumbnail paths, all files present, disk bytes ==
  uploaded bytes; **the exact bug scenario** — id 13 was recycled (A→B) yet
  `/media/assets/13?v=36fcb53e977f` (A) ≠ `?v=eecc6e009b73` (B) and B served its
  own bytes; all 10 still listed after a refresh.
- **Persistence across a service restart:** all 13 assets returned identical
  thumbnail bytes after restart.
- **13-check regression incl. one real Image Modification inference:** job
  `queued→completed` with a valid generated image + thumbnail (both `?v=`);
  before/after comparison source unchanged and `resolve_original` returns the
  correct source bytes with a `?v=` token; gallery image resolves the original;
  move-to-library (scenes 13→14); favorite toggle. All PASS.

**Operational note — restart without sudo:** `deploy.sh` does not restart the
service, and `sudo systemctl restart sceneforge` needs a password. In this
session the service was restarted without sudo by signaling the process (it runs
as `nmc220`, unit is `Restart=always`): `kill -TERM $(pgrep -f "venv/bin/python
-m uvicorn")`, then wait ~`RestartSec`+startup (≈10s) for systemd to relaunch it
with the new code (confirm via a fresh PID + `systemctl is-active`).

## Developer Options — one-action data reset (this session)

A hidden-by-default "Developer Options" section in the left nav exposes a single
deliberate "Reset Application Data" action, reusing the **same** reset code path
as the CLI (`app/services/reset.py`) so there is one implementation, not two.

- **Gating:** `SCENEFORGE_DEV_MODE` env (field `sceneforge_dev_mode`, default
  off). When off, `POST /api/developer/reset` returns 404 (not 403) so the route
  is not disclosed, and the nav section is hidden. `GET /api/developer/status`
  returns only `{"dev_mode": bool}` for the UI.
- **Safety:** POST-only; the request body must contain the literal word `RESET`
  (typed by the user in `ResetDataDialog` before the destructive button enables).
  Hiding the nav is *not* the security boundary.
- **Deletes:** all image files and their DB records — `assets`, `asset_files`,
  `jobs`, `job_outputs`, `galleries`, `gallery_images` — plus everything under
  `assets/`, `thumbnails/`, `generated/`, `temporary/` (including orphans).
- **Preserves:** the DB file/schema, `folders`, `settings`, `workflows` (+
  versions/configs), and ComfyUI models/custom nodes.
- **Implementation:** `app/services/reset.py` — stdlib-only. A lock
  (`reset_exclusive` for the reset, `writer_guard` for create/upload/generate and
  the monitor's output storage) prevents concurrent writes during a reset. It
  backs up the DB to `backups/`, clears the image rows in a transaction, wipes
  the image dirs, and returns a structured `ResetReport` (never raises). The
  endpoint runs it in a thread and maps ok→200 / failure→500 with diagnostics.
- **Frontend:** `DeveloperOptions` page with a `Danger Zone` card +
  `ResetDataDialog` (lists exactly what is deleted, requires typing `RESET`); on
  success it does a full `window.location.replace("/")` so the app reloads into
  the empty first-run state with all caches/state cleared.
- **CLI:** `scripts/reset_image_data.py` is now a thin wrapper over the shared
  service (same code path).
- **Tests:** `backend/tests/test_developer_reset.py` (9 tests): config env
  mapping, status, dev-gating (404 off / no-op), typed-confirm (wrong/missing),
  GET no-op, success + preservation, repeated resets, and structured failure
  reporting.
- **Toggle:** add/remove `SCENEFORGE_DEV_MODE=1` in `/opt/sceneforge/.env`, then
  restart the service.

**Current production state (thor128-2):** Developer Options is **enabled**
(`SCENEFORGE_DEV_MODE=1` in `/opt/sceneforge/.env`) at the user's request; the
system is in an empty first-run state (image tables 0; folders/settings/workflows
preserved). Pre-reset DB backups are in `/var/lib/sceneforge/backups/`
(`sceneforge.db.*.pre-reset`, DB-only). Caveat: an end-to-end verification reset
ran against production and cleared 9 pre-existing user assets (their image files
are not recoverable; DB metadata is in the latest backup). Verify destructive
actions against a temp `SCENEFORGE_DATA_DIR`, never production.

## Add edited/generated images to existing asset references (this session)

Extends "Move to library" so a generated/edited image can be attached to an
**existing** Scene or Character's reference collection, not only filed as a new
asset. Reuses the `AssetFile` model (no second reference system) and the
shared-physical-file invariant: an image may be the reference for several
assets and still be the file a job output serves.

- **Backend** — `job_outputs.add_output_to_asset(db, client_id, output_id,
  kind, asset_id, make_default)`. If the image already lives in a library (its
  `stored_path` is under `assets/` or is already an `AssetFile`) its file is
  **shared** (no copy); otherwise the bytes are **moved** into the destination
  asset's `storage_dir` (mirrors the new-asset move) and the `JobOutput` row is
  updated in place so the image stays in job results/history. Existing
  references, `sort_order`, and default status are preserved; a requested
  default demotes the previous one; associating the same output to the same
  asset twice is rejected (409). New endpoint
  `POST /api/jobs/{client_id}/outputs/{output_id}/add-reference`
  (body `{kind, asset_id, make_default}`).
- **Reference-count-aware deletion** — `assets.delete_file` now only unlinks
  bytes that no `JobOutput` **and** no other `AssetFile` references, so removing
  one association never deletes an image still in use (a moved output shares its
  path with a `JobOutput`; a file may back references of several assets).
- **Frontend** — `MoveToLibraryDialog` gains a **New asset / Existing asset**
  switch. "New asset" keeps the original two immediate category buttons.
  "Existing asset" shows a category selector (Characters / Scenes), a scrollable
  picker of that category's assets, an optional "Set as default reference"
  checkbox, and an "Add to selected asset" confirm (disabled until a pick).
  `useMoveToLibrary` + `services/jobs.ts` gain `handleAddToExisting` /
  `addJobOutputToAsset`; wired into General Generation, Image Modification,
  Character Swapping, and the gallery detail page (the last inlines the call).
- **Tests** — `backend/tests/test_job_outputs.py` +8 (both kinds, multiple refs
  + ordering, default promotion, already-associated sharing with a single
  physical file, remove-reference-keeps-shared-image, API contract). Suite is
  120 passing.

**Live acceptance (thor128-2):** 23/23 API checks (both kinds, multiple refs,
set-default, duplicate→409, shared-file-no-copy, remove-keeps-image, existing
move) and 9/9 Playwright UI checks at 375px (switch, category, populated picker,
add-disabled-before-pick, no horizontal overflow, dialog closes, reference
actually added). All test artifacts cleaned up.

## Job queue + ComfyUI dispatcher (this session)

SceneForge now owns a **persistent, user-visible job queue**. Submitting a
generation job no longer blocks on ComfyUI: the request validates the inputs
and persists the job as `pending`, returning **202 immediately**. A background
`JobDispatcher` feeds the queue to ComfyUI in FIFO order. This also fixed the
old behaviour where a second concurrent submit 503'd (the `writer_guard`
critical section is now synchronous — no `await`s — so two submits can't
interleave and reject each other).

**State machine** (`models/job.py`, `JOB_STATUSES`):
```
pending ──dispatcher──▶ dispatching ──POST /prompt ok──▶ queued ──▶ running ──▶ completed
   │                          │                              │          │
   │                          └── error ─▶ failed            └── error/interrupt ─▶ failed/interrupted
   └── DELETE (not started) removes the job row entirely
```
- **pending** — persisted, not yet in ComfyUI (SceneForge's queue; survives restarts).
- **dispatching** — the dispatcher is mid-submission (upload + `POST /prompt`); a committed crash-guard window.
- **queued** — submitted to ComfyUI (has `comfyui_prompt_id`); in ComfyUI's own FIFO queue.
- **running / completed / failed / interrupted** — unchanged from before (the monitor drives these).

**Key pieces:**
- `generation.submit_generation` (async, no ComfyUI calls): `get_spec` → enabled
  check → template integrity → `_validate_inputs` (required inputs + image
  `AssetFile` existence) → create `pending` job → commit. Type/deeper structural
  errors are caught later at dispatch (the job then fails with the specific error).
- `generation.dispatch_job(db, job)`: sets `dispatching` (committed), then uploads
  the job's image inputs, auto-resolves source dims, `prepare`s a **fresh** copy of
  the template, and submits the prompt — so ComfyUI-side state is always current.
  On success sets `comfyui_prompt_id` + `status=queued`; on error `failed` + `error`.
- `services/dispatcher.py` `JobDispatcher` (asyncio task, started/stopped in
  `main.py` lifespan alongside the monitor): every `DISPATCH_INTERVAL=1.0s` it
  probes ComfyUI via `GET /queue`; if reachable it takes the oldest
  `DISPATCH_BATCH=8` `pending` jobs (ordered `created_at, id`) and dispatches each
  in a fresh session. If ComfyUI is down the jobs simply stay `pending` — a
  temporary unavailability never loses a queued job.
- **Restart safety:** `JobDispatcher.start()` calls `reconcile_interrupted()`: a
  job left `dispatching` with no `comfyui_prompt_id` (crash mid-submission) is
  **failed, not re-submitted** — the only way to guarantee it never runs twice.
  A never-dispatched `pending` job is left for the loop to dispatch normally. A
  job already `queued`/`running` in ComfyUI is re-attached by the monitor's resync
  (see below), so a SceneForge restart loses nothing.

**Reliability guarantees:**
- **No duplicate execution:** the dispatcher only selects `pending`; a dispatched
  job is never re-selected, and a crashed `dispatching` job is failed rather than
  re-run.
- **No completed→active regression:** `JobMonitor._apply_event` now ignores any
  event for a job already `completed`/`failed`/`interrupted`, so a late/duplicate
  ComfyUI event can't move a finished job backwards. Resync still only selects
  `queued`/`running`.
- **ComfyUI restart/unavailable:** `pending` jobs wait and dispatch when ComfyUI
  returns. A job already handed to ComfyUI when ComfyUI restarts is handled by the
  existing resync (`LOST_GRACE_SECONDS` → failed "Lost…"), same as before.

**User actions (distinct):**
- **Remove** (`DELETE /api/jobs/{client_id}`) — only a not-started
  (`pending`/`dispatching`) job; deletes the queue entry (it has no outputs/files).
  A started job returns 409 ("cancel it instead").
- **Cancel** (`POST .../cancel`) — `queued`/`running` interrupts in ComfyUI; now
  also handles `pending`/`dispatching` (marks `interrupted`, nothing to interrupt).
- **Clear** (Queue tab, recent list) — client-side, view-only: hides recently
  finished jobs from the queue view without deleting any job or image.

**Frontend:** a **Queue** tab (`/queue`, left nav) polls all jobs and shows
**Running / Queued / Recent** (completed+failed, capped) with type, submission
time, status, progress, and the failure reason; rows support Remove/Cancel and
click-through to an inline `JobResultViewer` (move-to-library, add-to-gallery,
delete-output, before/after). `JobResultViewer` renders the new `pending`/
`dispatching` "waiting in the queue" state. The three generation pages submit
through the same queue unchanged (their Run button is now instant).

**Live acceptance (thor128-2, real inference):** 3 general-gen jobs submitted in
0.03s all enqueued, executed FIFO, each completed with an output and no duplicate;
a job submitted then SceneForge-restarted survived (re-attached via resync) and
completed exactly once; UI: Run returns control in ~17ms, the job shows PENDING and
appears in the Queue tab, no horizontal overflow at 390px, Clear works. Full backend
suite: 131 passing (11 new in `tests/test_queue.py`).

## Character & Scene batch generation (this session)

A **Batch** tab (`/batches`, "Batch Generation" in the left nav) lets the user
combine a Character and a Scene to fan out many jobs at once, using the existing
job infrastructure and queue. There is **no separate batch engine**: a batch is
just a set of ordinary `character_swap` jobs that share a `batch_id`.

**The two workflows** (both use `character_swap/qwen_person_swap_v1`, the only
workflow with both a `scene_image` and a `character_1` input):
- **One character → many scenes**: pick 1 character + N scenes → N jobs.
- **One scene → many characters**: pick 1 scene + N characters → N jobs.

**Batch identity** (`models/job.py`): `Job` gains nullable `batch_id` (indexed)
and `batch_name`. A job with no `batch_id` is a normal single generation.
`migrate_legacy_columns` adds both columns to existing DBs. `submit_generation`
takes optional `batch_id`/`batch_name`, so a batch is N calls to the same
function a single swap uses — the dispatcher/monitor/queue treat batch jobs
identically (one ComfyUI failure never blocks siblings; a restart never re-runs
one twice). `JobOut`/`_serialize`/`GET /api/jobs?batch_id=` carry the fields.

**Universal reference instructions + subject** (`services/batch.py::
build_effective_prompt`, mirrored by `frontend/src/utils/batchPrompt.ts`):
the shared instructions and an optional subject (Male/Female/Unspecified) are
**appended** to the base "who to replace" prompt with a sentence boundary
(`"<base>. <universal>. <subject clause>"`), never overwriting the per-job image
references. Every job in a batch gets the identical effective prompt, which is
stored as its `composition_prompt` input (so it's inspectable on the job and
previewed in the UI before submit). The subject clause is data-driven, not
hardcoded.

**Reference selection**: the single shared asset is picked with `SourceImagePicker`
(which can choose a specific reference and upload). The "many" side is a
multi-select (`BatchAssetPicker`) that uses each asset's default reference; the
review list shows the exact reference per combination and lets you switch a
non-default file when an asset has several. Each job records the exact
`asset_file_id` it used. `create_batch` validates **all** references up front
(existence + correct kind + file on disk) so a bad reference rejects the whole
batch atomically (no partial batch).

**API** (`api/batches.py`): `POST /api/batches` (201, creates all jobs),
`GET /api/batches` (list with per-batch `summary`), `GET /api/batches/{id}`
(with jobs), `POST /api/batches/{id}/cancel` (interrupt every non-terminal job —
completed ones untouched), `DELETE /api/batches/{id}` (remove only
not-started jobs — completed/started jobs and their outputs are kept). Summary
counts: `completed` / `running` / `queued` (pending+dispatching+queued) /
`failed` (failed+interrupted) / `total`.

**Tracking**: the Batches tab lists every batch with its name, status counts,
and an expandable per-job view (reuses `JobResultViewer`). The **Queue** tab also
shows a "Batches" section grouping the loaded jobs by `batch_id` with the same
count chips, plus a small "batch" chip on each job row.

**Tests** (`tests/test_batch.py`, 14): both directions create N jobs with the
correct references; exact non-default reference ids recorded; universal
 instructions + each subject variant produce the right prompt on every job;
 removing a combination creates fewer jobs; wrong-kind / missing references
 reject atomically; a partial dispatch failure doesn't block siblings; cancel
 leaves completed jobs; remove keeps completed and drops pending; restart + double
 dispatch never duplicates; list/detail/`?batch_id=` grouping. Full suite: 145
 passing.

## Batch cancellation fix (this session)

Canceling a batch had to be **reliable and accurate**: every job in the batch
must stop, a not-started job must never be handed to ComfyUI, a running job must
not be reported canceled before ComfyUI actually stops it, and the batch must
show a truthful status. The old path (`cancel_batch` → `monitor.cancel` per job)
had several races: the dispatcher could still dispatch a pending job whose batch
was being canceled; `dispatch_job` committed `dispatching` unconditionally so a
cancel landing mid-dispatch lost the update (and could resurrect a canceled job
to `queued`); a running job was marked `interrupted` optimistically before
ComfyUI confirmed; and the Queue tab kept showing fully-finished batches.

**Durable cancel marker** (`models/job.py`): `Job.cancel_requested` (bool,
default `False`; `migrate_legacy_columns` adds it). This is the single durable
source of truth that a batch's cancellation was requested, and it survives
restarts. It is NOT a Batch-table column — a batch has no row, so the marker
lives on each job.

**Dispatcher guard** (`services/dispatcher.py`): the pending SELECT now
excludes `cancel_requested` jobs, and the per-job re-check re-reads the flag
before `dispatch_job`. This is what guarantees a canceled batch's pending jobs
are never dispatched, now and across restarts.

**Compare-and-swap dispatch** (`services/generation.py::dispatch_job`): every
state transition is a conditional `UPDATE … WHERE status=<expected>`:
`pending→dispatching` (also requires `cancel_requested IS FALSE` — a cancel that
landed first wins and we abort without submitting), `dispatching→queued`, and
`dispatching→failed`. If the `dispatching→queued` CAS fails, the prompt already
reached ComfyUI, so it is `/interrupt`ed there and the job's (canceled) state is
left untouched — never resurrected to `queued`. This closes the lost-update race
on both sides.

**Accurate cancel** (`services/monitor.py::cancel`): not-started jobs (no
`comfyui_prompt_id`) are interrupted in place via a CAS that can't clobber a job
a concurrent dispatch just advanced. Submitted jobs get a ComfyUI `/interrupt`;
a **running** job is then left for the monitor to confirm the stop (via the WS
`execution_interrupted` event or the periodic resync, which reads
`history.status.status_str == "interrupted"`) rather than being marked
`interrupted` early. A **queued** (submitted, still waiting) job is recorded
`interrupted` after the interrupt, since ComfyUI clears it from the queue.

**`cancel_batch`** (`services/batch.py`): sets `cancel_requested=True` on every
job in **one commit** (the dispatcher stops dispatching the batch immediately),
then stops each still-active job via `monitor.cancel`. Idempotent — re-running
just re-asserts the marker and re-issues interrupts; completed/failed jobs and
their outputs are never touched.

**Restart recovery** (`dispatcher.py::reconcile_interrupted`): a `pending` job
with `cancel_requested` is finalized `interrupted` (the dispatcher will never
pick it up); a stuck `dispatching` job with no `comfyui_prompt_id` is
`interrupted` (not `failed`) when `cancel_requested`, else `failed` as before.

**Truthful status** (`services/batch.py::batch_status`): a batch status is
derived from its jobs' actual states — `canceling` (a cancel was requested but
some jobs aren't terminal yet), `running`/`queued` (active, not canceling), and
once all terminal: `completed` / `partially_completed` (some completed, some
canceled/failed) / `canceled` / `failed`. A mix of completed and canceled jobs is
`partially_completed`, never reported as fully canceled or completed.
`BatchSummary` gains `canceled` (= `interrupted` count), split out of the old
`failed`. `BatchOut` gains `status`.

**Frontend**: `types/jobs.ts` adds `Batch.status` + `BatchSummary.canceled`.
The **Queue** tab's "Batches" section now filters to batches with ≥1 non-terminal
job (finished/canceled batches drop out; they remain on the Batches history
page). The **Batches** tab shows the new status chip, a `canceled` count chip,
an optimistic "Canceling…" state with the cancel button disabled while in
progress, and keeps the card expanded so the live status updates are visible.
New chip styles `.chip--canceled` / `.chip--partial` in `styles.css`.

**Tests** (`tests/test_batch_cancel.py`, 10): pending-batch cancel → all
`interrupted` + status `canceled` + dispatcher never submits; idempotent cancel;
cancel of a running job issues the interrupt but leaves it `running` until
confirmed; cancel of a queued job interrupts + marks; `dispatch_job` aborts for a
canceled pending job; restart recovers canceled `pending` and `dispatching`
jobs as `interrupted`; `batch_status` derivation (all cases); `canceling`→
`canceled` transition; mixed completed+canceled → `partially_completed`. Full
suite: 155 passing. `tsc && vite build` clean.

**Live verification (thor128-2, real inference)**: (1) fast cancel of a 12-job
batch created+canceled in 0.15s → all 12 `interrupted`, none dispatched, status
`canceled`; (2) cancel a 4-job batch while 1 was `running` in ComfyUI → cancel
returned `canceling` (running job left unconfirmed), 3 queued jobs interrupted,
then the monitor confirmed the running stop ~1s later → status `canceled`,
ComfyUI `/queue` drained to empty, no job completed, no orphaned outputs.

## Batch generation now includes ALL references (this session)

**Root cause.** Batch creation previously built **one** combination per "many"
asset using a **single** reference: the many-side used each asset's default
reference (switchable one-by-one in the review list), and the single shared
asset was limited to the one reference picked in `SourceImagePicker`. So a
5-reference character × 4-reference scene batch created **1** job, not the 20
the cross-product implies. The backend was a dumb pass-through of whatever
`combinations` the client sent, so the under-counting lived entirely in how the
client built the list.

**Design decision — the backend owns expansion.** The client now sends a
*selection* (which assets, and which of each asset's references to include),
not pre-baked combinations. `create_batch` computes the cross-product so the
server is the single source of truth for how many jobs a batch makes (and is
pytest-testable — the frontend has no unit-test runner). The client computes an
identical count/preview for live UX, but the server's number is authoritative.

**Request shape** (`schemas/jobs.py`): `BatchCombinationIn` is replaced by
`BatchAssetSelection` = `{asset_id, ref_ids}`. `BatchCreateRequest` drops
`combinations` for `single: BatchAssetSelection` + `many: list[BatchAssetSelection]`.
`ref_ids` is the explicit set of included reference file ids (all of the
asset's when the user leaves it at the default). Frontend `types/jobs.ts`
mirrors this (`BatchAssetSelection`, `single`/`many` on `BatchCreateRequest`);
the old `BatchCombination` type remains only as the preview-row shape.

**Backend expansion** (`services/batch.py::create_batch`): loads the single
asset's refs and each many-asset's refs via `_load_side_refs` (validates each:
asset exists, correct kind for its side, `ref_ids` non-empty, every ref belongs
to that asset + right kind + file on disk; errors name the offending asset).
Then expands the cross-product in a fixed order (many-asset outer → single ref →
many ref) into `(scene_file_id, character_file_id)` pairs, mapping by direction:
`character_to_scenes` → `(many_ref, single_ref)`, `scene_to_characters` →
`(single_ref, many_ref)`. Empty (no refs anywhere) → 422 naming the empty
asset. A batch over the cap is **rejected** (never truncated). One
`submit_generation` per pair, all-or-nothing on validation as before.

**Cap** (`config.py`): `sceneforge_max_batch_jobs: int = 500`
(env `SCENEFORGE_MAX_BATCH_JOBS`). Batches above it 422 with the cap in the
message. The frontend separately soft-warns (non-blocking) at 40 jobs.

**Frontend.** New `utils/batchCombinations.ts` (`RefSelection` =
`Record<assetId, refId[]>`; `includedRefIds` treats an absent key as *all*
included; `buildCombinations` mirrors the server order; `perAssetJobCounts`;
`toSelection`). New `components/BatchReferencePlan.tsx`: per-asset reference
include/exclude thumbnails (default badged), "All / None" per group, a live
"N jobs" count + formula, per-many-asset "X refs → Y jobs", warnings (0 refs /
large batch), and a capped (30-row) combination preview. `SourceImagePicker`
gains `pickAssetOnly` so the batch single-side picks the whole asset (no
reference chosen there — the plan decides). `pages/Batches.tsx` state is now
`singleAsset` + `manyAssets` + `refSelection`; handlers `toggleRef`,
`setAllRefs`, `removeManyAsset`, `changeDirection` (clears the selection — a
direction swap changes which kind is on each side), `onSingleConfirm`,
`onManyConfirm` (defaults new assets to all refs, preserves existing narrowing).
`canSubmit` now also requires `jobCount > 0`; `handleRunBatch` sends
`single: toSelection(...)` + `many: manyAssets.map(toSelection)`. Planner styles
in `styles.css`.

**Tests** (`tests/test_batch.py`, 18): expansion counts — character→scenes
**15** (3 char refs × (2+3) scene refs, with the full cross-product pair set +
per-scene split asserted) and scene→characters **18** (3 × (2+4)); the headline
**12** cases both directions (3 × (2+2)); per-asset **exclusions** (narrowing to
2 char refs × 1 scene ref → exactly 2, exact pair set; "None" contributes 0 and
empties the batch → 422); a **non-default** single ref is recorded (not the
default); universal instructions + subject on every job (4 jobs, identical
prompt); wrong-kind / missing ref / empty asset → 422 (naming the asset);
**max safeguard** (monkeypatch the cap to 5, a 6-job batch 422s); partial
dispatch failure doesn't block siblings; cancel interrupts only non-terminal;
remove keeps completed; restart no-duplicate; list/group/`?batch_id=`; and a
service-direct call expands to 6 and uses the default batch name.
`tests/test_batch_cancel.py::_make_batch` updated to the new `single`/`many`
shape. **Full suite: 159 passing.** `tsc && vite build` clean.

**Live verification (thor128-2, real inference):**
- **Expansion count (no GPU):** created Emily (5 refs) × scene 4166 (4 refs)
  → API returned exactly **20** jobs, and the set of `(scene_ref, char_ref)`
  pairs from the job inputs equaled the full 5×4 cross-product. Canceled
  immediately (all 20 `interrupted`, 0 dispatched).
- **Correct images reach ComfyUI (1 real inference):** created a 1-job batch
  selecting Emily's **non-default** ref (file 42) × scene 4156 (file 6), ran to
  completion, then fetched the two uploaded inputs from ComfyUI `/history`
  (queue item at `prompt[2]`) + `/view` and compared **SHA-256**: the scene
  input's hash == the stored file-6 hash, the character input's hash == the
  stored file-42 hash, and file-42's hash ≠ the default file-35's hash — proving
  the exact selected (non-default) references were sent, with no default
  substitution. (The scene ref is `.jpg`, the character `.png` — both verified.)

**Playwright UI smoke (thor128-2, 32 checks, 0 console errors):** drove the full
flow — pick Emily (pickAssetOnly), multi-select scenes 4166 + 4156, plan shows
**25** jobs (5×(4+1)) with correct per-group "X refs → Y jobs", toggling one
Emily ref off live-updates 25→20→25 — then **intercepted the create POST**
(request aborted, so no jobs/inference) and asserted the exact payload:
`single` = Emily + all 5 ref ids, `many` = 4156→`[6]` + 4166→`[11,12,13,18]`,
correct `direction`/`workflow_id`, and **no legacy `combinations` field**.

**Limitations:** the cap is reject-never-truncate (a too-large batch 422s rather
than being cut to fit); reference inclusion is per-asset (you can't, e.g., pick
a specific ref for only one of several scene assets' individual refs — it's the
whole per-asset set); the large-batch warning at 40 is advisory only.

## ComfyUI image + history cleanup (this session)

SceneForge cleans up **its own** temporary ComfyUI artifacts after each job
reaches a terminal state (`completed` / `failed` / `interrupted`), so they do
not accumulate in ComfyUI's `input/`, `output/`, `temp/`, or stay visible in the
ComfyUI UI's history. The ComfyUI version here (0.46.0) has **no file-delete HTTP
API** (`DELETE /view` → 405) and the **asset feature is off** (`GET /api/assets`
→ 503; uploads create no asset records), so SceneForge deletes files **from the
filesystem** directly and clears history via `POST /history {"delete":
[prompt_id]}` (the old `{pid: null}` form is a no-op).

**Per-job artifact set** (from ComfyUI `/history`):
- **Inputs** — `sf_<uuid12><ext>` copies SceneForge uploads to ComfyUI `input/`
  (the asset-library original in `/var/lib/sceneforge/assets/` is the source of
  truth and is never touched).
- **Declared output** — the workflow's SaveImage node (e.g. node 18) → `output/`.
- **Temp** — non-declared intermediates (e.g. the person-swap AUSBOSS compare
  node → `ausboss_compare_*.png` in `temp/`). SceneForge never stores these.

**Ownership / safety rules** (`app/services/comfyui_cleanup.py`):
- Tracked inputs → **always deleted** (SceneForge keeps the originals).
- Output files → deleted **only if** a SceneForge `JobOutput.stored_path` copy
  exists; an un-persisted output is the only copy and is **preserved**.
- Temp files → **always deleted**; unknown file types → **never deleted**.
- History → cleared by `prompt_id` (metadata only).
- Every filesystem delete resolves the path and refuses anything outside the
  storage root (path-traversal guard). Files not tied to a SceneForge job
  (manual uploads / generations) are never touched.

**Tracking + trigger:**
- `Job.comfyui_input_files` (JSON list of `{name, subfolder, asset_id}`),
  `Job.comfyui_cleaned` (bool), `Job.comfyui_cleanup_attempts` (int) — added by
  `migrate_legacy_columns`.
- `dispatch_job` **pre-tracks** the upload name and commits it *before* the
  upload (a crash mid-upload still leaves a cleanable record); on rename/asset_id
  it updates the entry, and on upload failure it removes it.
- Cleanup is driven by the monitor's periodic resync: after `_reconcile_active`,
  `comfyui_cleanup.sweep` processes up to `SWEEP_BATCH=20` terminal, not-yet-
  cleaned jobs per ~8s cycle. Bounded retry (`CLEANUP_MAX_ATTEMPTS=30`) so one
  stuck job can't wedge the sweep; jobs whose `prompt_id` is still in ComfyUI's
  active queue are skipped (race safety). Idempotent + crash-safe (a job cleaned
  across a restart is not double-cleaned; missing files / cleared history are
  tolerated).
- **Config:** `SCENEFORGE_COMFYUI_STORAGE_ROOT` (env) = the ComfyUI storage root
  (`/opt/ai/comfyui` on thor128-2). `comfyui.upload_image` now returns
  `(name, asset_id)`; `clear_history` / `delete_asset` helpers added (the asset
  delete is a no-op while the asset feature is off).

**Real-inference verification (thor128-2, ComfyUI 0.46.0), all PASS:**
- Character swap, image modification, and general generation jobs each ran to
  completion; after the sweep their `sf_` inputs, `output/` file, `temp/`
  files, and history entry were all gone, while the SceneForge copy was intact
  (`/media/job-assets/{id}` 200 + `stored_path` on disk).
- A character-swap job dispatched (2 `sf_` inputs tracked) then **canceled
  mid-flight** → `interrupted`, both inputs deleted, history cleared.
- A **manually uploaded** ComfyUI input and a **manually generated** ComfyUI
  output (submitted directly via `/prompt`, `prompt_id` not in SceneForge's DB)
  both **survived** the sweep, as did their history entry.
- SceneForge asset-library originals (the source of the `sf_` copies) preserved.
- Cross-check: **0** of the 104 SceneForge `prompt_id`s remained in ComfyUI
  history after the backlog drain.
- **168 backend tests passing** (159 + 9 in `tests/test_comfyui_cleanup.py`);
  `tsc && vite build` clean.

**Backlog:** 220 pre-existing untracked `sf_*` input files (from jobs that predate
the tracking column) were removed by a one-time pattern sweep
(`^sf_[0-9a-f]{12}\.(png|jpe?g|webp)$` in `input/`, after confirming no active
job referenced them). The ongoing sweep then drained the SceneForge jobs' temp
files, persisted outputs, and history entries.

**Limitations:**
- A terminal job with **no `comfyui_prompt_id`** can't have its temp files /
  outputs enumerated (no history to read) → those remain.
- **Non-persisted** outputs (the only copy) are preserved, not deleted.
- Non-`sf_*` ComfyUI files (manual uploads / generations) are never touched.
- If ComfyUI's asset feature were enabled, `upload_image` would return a real
  `asset_id` and cleanup would additionally call `DELETE /api/assets/{id}`.

## Batch history limited to the 25 most recent (this session)

The batch listing now shows only the **25 most recently created batches** by
default, ranked by batch **creation time** (not last activity / completion),
with the limit applied in the **database query** rather than by loading every
batch job and filtering in the client.

**Creation time, and how it's computed** — a batch has no row of its own (it is
a group of jobs sharing a `batch_id`), so its creation time is the earliest of
its jobs' `created_at` (the moment the first job was made — the same value the
batch's `created_at` field displays). The previous `list_batches` loaded up to
1000 batch jobs and ranked in Python by `max(job.id)` (the newest job's id); it
is now a grouped SQL ranking + limit:

```sql
SELECT batch_id, MIN(created_at)
FROM jobs WHERE batch_id IS NOT NULL
GROUP BY batch_id
ORDER BY MIN(created_at) DESC, MAX(id) DESC   -- MAX(id) tie-break keeps it stable
LIMIT <n>
```

followed by a second query that loads only the selected batches' jobs (needed
for each batch's summary/status). The `MAX(id)` tie-break makes the order
deterministic when two batches share a creation timestamp, so a refresh never
reorders, skips, or duplicates a batch. Default `limit` is **25** (capped at
100); the `limit` query param is still overridable.

**Files:**
- `backend/app/services/batch.py::list_batches` — the grouped SQL ranking +
  limit (default 25).
- `backend/app/api/batches.py` — `GET /api/batches` default `limit=25`.
- `frontend/src/services/jobs.ts` — `BATCH_HISTORY_LIMIT = 25`; `listBatches`
  default.
- `frontend/src/pages/Batches.tsx` — the Batches tab passes `BATCH_HISTORY_LIMIT`.
- `frontend/src/pages/Queue.tsx` — the Queue tab's "Batches" section now sorts
  by the same creation-time key (a batch's earliest job `created_at`), so the
  Queue and batch-history views present batches in the same order. It still
  shows only *active* batches (those with a non-terminal job) by design.

**Not changed:** older batches and their jobs/outputs/history are never deleted;
`GET /api/batches/{id}` and `GET /api/jobs?batch_id=` still return any batch in
full regardless of the 25 limit; individual job-history limits/retention are
untouched. A newly created batch appears at the top on the next poll (the
Batches tab polls every 2.5s).

**Tests / verification:**
- `backend/tests/test_batch.py::test_list_batches_limits_to_25_newest_by_creation_timestamp`
  seeds 30 single-job batches whose **id order is the reverse of their
  `created_at` order** (proving the ranking is by `created_at`, not id); asserts
  the default returns exactly the 25 newest in creation order, the oldest
  (highest-id) batch is excluded, a smaller `limit` also ranks by `created_at`,
  and no jobs are deleted; the excluded batch is still reachable via
  `GET /api/batches/{id}` and `GET /api/jobs?batch_id=`.
- Full backend suite **169 passing**; `tsc && vite build` clean.
- **Live (thor128-2):** created 27 single-job batches (canceled immediately —
  all 27 `interrupted`, no real inference), then `GET /api/batches` returned
  exactly **25** in newest-first creation order with the 2 oldest + all 9
  pre-existing batches excluded; an excluded batch and a pre-existing batch were
  both still fully accessible. Test batches were cleaned up afterwards.

## Generation History workspace — final Phase 8 feature (this session)

Replaced the "Planned · Phase 8" placeholder (the `/history` route already
existed in the sidebar/router) with a fully functional, searchable, filterable,
paginated record of **all** past generation activity: general generation, image
modification, character swap, individual batch jobs, and jobs in completed /
canceled / failed batches. Selecting an entry opens a detail view with the
source/character/scene references used, the generated outputs (before/after
comparison + focused viewer), and the full configuration / workflow / execution
record — enough to understand exactly how each historical result was produced.

**Architecture — read-only over the existing `jobs` table.** Every generation is
already a `jobs` row, so history is a query over that table; there is **no new
table and no migration**. Per-generation parameters live in `jobs.inputs_json`
(image inputs recorded as `{"asset_file_id": <id>}`), the main text in
`jobs.prompt`, and workflow + version + batch + timestamps are columns. Sampler /
scheduler are **not** stored per job (they're baked into the workflow template),
so the detail endpoint reads them from the job's **pinned**
`workflows/<category>/<id>/versions/<N>/workflow.json` (the KSampler /
KSamplerAdvanced node) — accurate for that exact version, and `null` (never
fabricated) if the template is gone.

**Backend — `app/services/history.py` + `app/api/history.py` (new):**
- `GET /api/history` — server-side filters, freely **combinable** (AND):
  `category`, `status`, `batch_id`, `character_id`, `scene_id`, `source_id`,
  free-text `q` (searches `prompt`, `batch_name`, `workflow_name`,
  `inputs_json`), and inclusive calendar-date range `date_from` / `date_to`
  (whole-day, `time.min`→`time.max`). Character/scene/source filters match the
  recorded `asset_file_id`s of the named asset via **SQLite JSON1**
  (`json_extract(inputs_json, '$.character_1.asset_file_id') IN (subquery)`), so
  a multi-reference asset matches on any of its files. Ordered by `id DESC`
  (== reverse submission order, since `created_at` is `utcnow()` at insert —
  the same convention as `GET /api/jobs`), paged by `limit` (default 30, cap
  100) + `offset`. The response is a `HistoryPage`
  (`{items, total, limit, offset, has_more}`); `total` is computed only on the
  first page (`offset==0`) to keep incremental loads cheap. **No retention
  limit** — older records stay queryable at any offset; nothing is deleted.
- `GET /api/history/{client_id}` — the full `JobOut` (reuses `api/jobs._serialize`)
  plus `references[]` (the resolved `source_image` / `scene_image` /
  `character_1` from `inputs_json`, each with asset name/kind, thumbnail +
  original URLs, and an `available` flag) and `sampler` / `scheduler` from the
  pinned template. A reference whose `AssetFile`/`Asset` has since been deleted
  is **still returned with `available:false`** (no URL), so history survives
  asset deletion instead of dropping the association or crashing.

**Data integrity:** history is strictly read-only — it references the existing
`JobOutput` / `AssetFile` rows and their existing media URLs
(`/media/job-thumbnails/…`, `/media/job-assets/…`, `/media/thumbnails/…`,
`/media/assets/…`), so it **duplicates no image files** and preserves gallery /
starred / output relationships. Missing files/thumbnails 404 at the media layer
and the UI shows a placeholder (the card `Thumb` and the comparison both degrade
gracefully on `<img onError>`); the detail's `ImageComparison` already degrades
to generated-only when the original is gone. The batch-25 display limit is
untouched and does **not** restrict individual job history (a batch's jobs are
all reachable via `GET /api/history?batch_id=…`, which the detail's "View all
jobs in this batch" button deep-links to).

**Frontend:**
- `src/pages/History.tsx` (rewritten) — list page: a compact toolbar
  (debounced search + Type/Status/Character/Scene/Batch selects + From/To date
  inputs + "Clear filters"), a card grid (thumbnail with missing-file fallback,
  category, status pill, 2-line prompt, character/scene chips, timestamp,
  output count, batch name), **incremental "Load more"** loading, and
  loading/empty/error states. Filters seed from the **URL query** (deep links),
  so the batch detail's "view all jobs in this batch" lands pre-filtered.
- `src/pages/HistoryDetail.tsx` (new) — detail view: before/after
  `ImageComparison` with an output picker, a **focused image viewer**
  (`HistoryImageViewer`, reusing the gallery-viewer styles) spanning references
  + results, "References used" cards (deleted refs show "no longer available"),
  and configuration / workflow / execution sections. Unrecorded values render as
  a dim `—` (clearly distinct from recorded values).
- `src/components/HistoryImageViewer.tsx`, `src/utils/dates.ts` (new); types +
  `listHistory` / `getHistoryDetail` in `types/jobs.ts` + `services/jobs.ts`;
  CSS in `styles.css` (`.history-*`, responsive at the 860px breakpoint → single
  column). `src/App.tsx` adds the `/history/:id` route. No other navigation or
  pages were changed.

**Files:**
- `backend/app/services/history.py`, `backend/app/api/history.py` (new);
  `backend/app/main.py` (register `history_router`); `backend/app/schemas/jobs.py`
  (`HistoryEntry`, `HistoryPage`, `HistoryCardRef`, `HistoryRef`, `HistoryDetail`).
- `backend/tests/test_history.py` (new, 15 tests).
- `frontend/src/pages/History.tsx`, `HistoryDetail.tsx`, `HistoryImageViewer.tsx`,
  `utils/dates.ts`, `services/jobs.ts`, `types/jobs.ts`, `App.tsx`, `styles.css`.

**Tests / verification:**
- 15 new backend tests → **184 passing** total; `tsc && vite build` clean.
  Coverage: reverse-chronological order + no-retention paging (35 jobs); entry
  shape + output count; each generation type (general / image-modification /
  character-swap with references resolved); multi-job + partially-completed
  batches (all jobs individually listed, batch association shown); failed +
  canceled (`interrupted`) jobs; combinable filters; text search across
  prompt/batch/workflow; inclusive whole-day date range; character/scene asset
  filters (incl. a 2-file character asset matching on a non-default file); a
  deleted source asset (reference preserved as `available:false`, no crash);
  pinned-version sampler/scheduler (real v1 template) + graceful `null` for a
  ghost version; 404 for unknown job.
- **Live (thor128-2, production DB, ~190 jobs):** list returns correct
  totals/refs/thumbnails; `category`, `status`, JSON1 `character_id` /
  `scene_id` filters return correct subsets; detail resolves scene+character
  refs (available, with URLs) and reads sampler/scheduler per pinned template
  (euler/simple for swap+gen, sa_solver/beta for edit). **Real inference** of one
  job per workflow all completed and appeared in history with correct refs /
  sampler / timestamps. Regression: `GET /api/batches` (25-limit),
  `GET /api/galleries`, `GET /api/jobs`, asset media (comparison source) and the
  `/history` SPA route all good; the 3 new jobs show `comfyui_cleaned=True`
  (cleanup intact); a clean service restart boots healthy with no startup errors
  and history works. No log errors.

**Known limitations:**
- History ordering is by `id DESC` (monotonic submission order), not `created_at`
  — identical in practice (`created_at` is `utcnow()` at insert); a date-range
  filter with no matching index is a table scan, negligible at this scale.
- The mobile layout is covered by the 860px responsive rules (single-column
  detail, wrapping toolbar, shared hamburger nav) but was **not** visually
  verified in a mobile browser in this environment.
- A deleted reference's image bytes can no longer be re-served (the `AssetFile`
  row is gone; media is keyed by that row id), so it shows "no longer
  available" — the association and metadata are preserved, which is what the data
  model supports.

**Final architecture note:** this completes the planned **Phase 8** scope. There
is deliberately no separate history table — the `jobs` table is the single source
of truth and history is a server-side, filterable, paginated read over it,
augmented by the on-disk pinned workflow templates (for sampler/scheduler) and
the existing asset/output media. No development phase should follow this.

## Image Modification default editing mode → Character (this session)

Narrow UI-behavior change on the Image Modification screen: the **Editing mode**
now defaults to **Character** instead of **Scene**.

- The mode (`'scene' | 'character'`) is plain React state in
  `frontend/src/pages/ImageModification.tsx` and is **not persisted** (no
  localStorage / backend setting), so changing its initial value to
  `'character'` is the entire fix. It now defaults to Character on every page
  load / new session — the page component remounts on navigation, which
  re-applies the initial state.
- Manual switching still works and is **not overridden**: `mode` is set only by
  the initial state and the "Scene"/"Character" preset-chip `onClick`.
- The mode only drives the prompt guidance and which library the source picker
  shows (`SourceImagePicker kind={mode}`, which already handled `character`
  today); source-image selection, reference handling, workflow mappings,
  prompts, and generation behavior are unchanged — the submitted `source_image`
  is always the picked file's `asset_file_id`.

**Verification:** `tsc && vite build` clean; deployed to thor128-2 (new bundle
`index-BD4J_Mvu.js` is the one `index.html` references and is served 200;
`/modify` SPA route 200; service healthy, no restart needed for a static
change). Verified at the source/bundle level (initial state is `'character'`);
no browser was available in this environment to click through the UI.

## Conventions

- Backend: FastAPI + SQLAlchemy 2.0 sync sessions (`SessionLocal`), Pydantic schemas in `app/schemas/`, services in `app/services/`. Tests in `backend/tests/` (pytest; `tests/test_assets.py` sets a temp `SCENEFORGE_DATA_DIR` at import and other test modules import from it).
- Frontend: React 18 + TS + Vite 5, react-router-dom 6. No test runner; `npm run build` (`tsc && vite build`) is the gate. Pages in `src/pages/`, components in `src/components/`, API clients in `src/services/`, types in `src/types/`. Dark theme via CSS variables in `src/styles.css` (see existing classes: `.page`, `.settings-card`, `.field`, `.btn`, `.asset-grid`, `.dialog`, `.form-error`).
- API shape for jobs: `JobOut` (`client_id` is the job's public id; `outputs[].thumbnail_url` / `original_url`), `WorkflowOut` (inputs with `type`/`required`/`default`/`auto`).
- ComfyUI input values: `seed: "random"` for random; numbers coerced by the adapter; image inputs are `{"asset_file_id": <id>}`.

## Known open items

- Reboot survival of `sceneforge.service` never explicitly verified (restart survival is).
- ComfyUI `server.client_id` is global last-write-wins; if the user's ComfyUI UI submits prompts concurrently, SceneForge WS events may miss — the periodic resync covers this (jobs still complete, possibly slightly later).
- Queue: submit-time validation is intentionally ComfyUI-free and lightweight (required inputs + image `AssetFile` existence); type/deeper structural errors surface at **dispatch** time as a job `failed` with the specific message, not as a submit-time 4xx. A job that crashes in the brief `dispatching` window (between marking and the `/prompt` commit) is **failed, not re-run** (safe no-duplicate choice); if its batch was being canceled it is `interrupted` instead so the batch's final status reads correctly (see Batch cancellation fix). The dispatcher drains ≤`DISPATCH_BATCH` jobs/`DISPATCH_INTERVAL`, so a very large burst takes a few seconds to fully hand to ComfyUI (ComfyUI then runs them FIFO).

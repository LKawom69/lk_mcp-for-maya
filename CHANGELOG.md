# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Opt-in file log**: `MAYA_MCP_LOG_FILE` (or `--log-file`) also writes
  the server log to a file, rotated at 2 MiB with 3 old files kept;
  `MAYA_MCP_LOG_LEVEL` sets its level (default INFO). stderr keeps its
  level. A failed session probe is now logged at INFO with its reason and
  the cooldown before the next probe, so a slow rediscovery can be traced.
  Evidence: `tests/test_fork_logging.py::TestSetupLogging::test_file_gets_info_while_stderr_stays_at_warning`,
  `tests/test_fork_logging.py::TestProbeLogging::test_failed_probe_is_logged_at_info`.

## [0.8.1] - 2026-12-10

First release of the fork LKawom69/lk_mcp-for-maya: connection stability,
background renders, opt-in Deadline submission and FX helpers, checked
against a live Maya 2023 + Redshift 3.5 + Deadline 10 session. Details,
verified facts and traps: `docs/FORK_NOTES.md`.

### Added

- **13 fork tools.** Local background renders on a scene copy
  (`scene_render_start`, `render_job_status`, `render_job_cancel`); opt-in
  Deadline (`deadline_workers`, `deadline_submit`, `deadline_job_status`)
  with a Worker check before submitting, the job fields of a customized
  studio Maya submitter, `dry_run`, and an optional JSON template
  (`MAYA_MCP_DEADLINE_TEMPLATE`); FX helpers (`fx_nparticle_emitter`,
  `fx_ncache_create`, `fx_ncache_list`, `fx_ncache_delete`,
  `fx_vdb_import`, `fx_mash_network`, `fx_alembic_import`). TDQS disclosure
  elements for these tools are exempted until 0.9.0.
- **`execute_code`** runs as one undo chunk by default
  (`MAYA_MCP_UNDO_DEFAULT`), returns printed output, takes a per-call
  `timeout`, and turns Maya API values into JSON.
- **Limits via environment** (`MAYA_MCP_TIMEOUT`, `MAYA_MCP_MAX_TIMEOUT`,
  rate limits, `MAYA_MCP_ALLOW_RULES`, render and Deadline paths).

### Fixed

- After a timeout or cancelled request, later calls no longer read the
  previous call's late answer or fail on an id mismatch: the connection is
  dropped and reopened.
- Injected helper modules are re-injected after a Maya restart instead of
  failing with `ModuleNotFoundError`.
- The server answers the MCP handshake while Maya is busy (the first
  session scan runs in the background).
- The `code-eval` rule no longer blocks `mel.eval(...)`.
- Deadline: Worker blocks are no longer split at blank lines (rendering
  Workers lost their current job); Workers without pools or groups no
  longer match a named one; `dry_run` warns about unsaved changes.
- `fx_ncache_create` is one undo step; `render_job_status` with
  `log_lines=0` returns no log.

## [0.8.0] - 2026-11-16

Maya correctness plus governance release. World bounding boxes now match Maya's
own for geometry that fills its box, and stop widening with hierarchy depth;
camera framing, zone geometry and query payloads report lengths in the scene's
working unit; `scene_plan` recommendations recognize all seven zones and search
the four with a query table (entrance, display, furniture, lighting), survive a
partially measured zone envelope, and run off the event loop under a 5 s soft
budget with offline circuit-breaking. The security audit's remaining sanitizer
and checkout gaps are closed, `safe_mode` gets a deny-by-default allowlist
matrix, and validator registration answers hostile `str` subclasses with its own
error envelope. CI now fails closed on an untrustworthy mypy run and checks the
key jobs' wiring; the historical mypy baseline is retired and the MCP tool set
is unchanged.

### Fixed

- **World bounding boxes no longer widen layer by layer when a rotated child
  sits under a rotated parent (#273, Refs #266)** —
  `_world_bbox()` read `MFnDagNode.boundingBox` on the node itself. On a
  transform that box is already axis-aligned and already widened by each
  child's own rotation, so a rotation above it could only add more; nothing
  could un-rotate it. A 10 cm cube with a +30° parent and a -30° child (the
  two rotations cancel in world space) measured 18.66. The helper now walks
  the shapes at or below the node and puts each shape's object-space box
  through that shape path's inclusive matrix: every box is transformed once,
  so the looseness no longer compounds with depth. Nodes with no readable
  shape keep the cached-box read. `MDagPath.child()` hands back an MObject on
  Maya 2024, so the walk extends the path it is on with `push()` instead of
  assuming a path; `MBoundingBox` there has no `isEmpty()`, so a shape whose
  box reads Maya's default (0,0,0)..(0,0,0) in object space is checked by
  vertex count (`MFnMesh.numVertices`, with `polyEvaluate` as the fallback
  because `MFnMesh` refuses a mesh node with no geometry data): 0 vertices is
  empty and is skipped,
  one vertex on the object origin is real and is kept (an empty mesh would
  otherwise pull a far-away union back to the origin). Live
  Maya 2024 reports the case as 10 (old: 18.66), equal to
  `cmds.exactWorldBoundingBox`; `get_scene_graph` measured 10.21 ms at 115
  objects and 86.57–151.01 ms at 1015 across four runs, while one 200-deep
  chain (216 objects) took 145–373 ms — the O(depth^2) shape a nested
  hierarchy costs, outside the object-count target. Geometry that does not
  fill
  its own box can
  still measure up to one axis-alignment too wide, but no longer by layer;
  the `scene_snapshot`, `scene_measure`, `scene_assert` and `scene_inspect`
  tool descriptions state that boundary.
  Broken version: 0.7.0 and earlier; fixed version: 0.8.0.
  Evidence:
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_child_rotation_cancelling_the_parent_reports_the_true_width`,
  `tests/test_maya_stub.py::TestSceneGraph::test_cached_box_is_loose_but_the_module_walks_shapes`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_translate_is_applied_once`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_nested_child_under_a_moved_parent`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_shape_path_still_matches_the_exact_box`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_a_default_box_shape_is_skipped_but_a_real_point_is_kept`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_an_empty_mesh_and_a_vertex_on_the_object_origin_are_told_apart`,
  `docs/evidence/probes/probe-273-world-bbox-shape-walk-gui-maya2024.json`.

- **Error messages redact UNC shares and absolute Unix paths (security audit
  VULN-003)** —
  `sanitize_error_message` matched drive-letter paths and `/home`/`/Users`
  only, so `/opt/...`, `/var` or `\\server\share\...` in an exception text
  reached the MCP client verbatim and disclosed the host directory layout.
  Absolute paths are now redacted wherever they appear: one-segment Unix
  paths, both slash forms of a UNC share, `file:`/`smb:` URLs, and URL text,
  which loses its host along with its path. A path run ends at whitespace or a
  quote, so punctuation straight after a path is swallowed with it. A
  directory name containing a space keeps its tail; that is the shape still
  visible. The drive-letter rule gained a path boundary: it read the `s://` in
  `https://host/a` as drive `s:` and mangled URLs in error text.
  Broken version: 0.7.0 and earlier; fixed version: 0.8.0.
  Evidence:
  `tests/test_security.py::TestSanitizeErrorMessagePaths::test_absolute_unix_path_outside_home`,
  `tests/test_security.py::TestSanitizeErrorMessagePaths::test_single_segment_absolute_path`,
  `tests/test_security.py::TestSanitizeErrorMessagePaths::test_unc_share_path`,
  `tests/test_security.py::TestSanitizeErrorMessagePaths::test_forward_slash_share_path`.
- **Camera framing converts to the scene's working unit before placing the
  camera (#272, Refs #266)** —
  `create_camera_shot` computed the target size and camera position from
  OpenMaya centimetres, then handed them to `cmds.move`, which reads the
  scene's working unit. A centimetre scene made the two agree, so the default
  scene never showed it; in a metre scene the camera landed 100x too far and
  the target never entered the frame. The position and box size now convert
  once through `MDistance`, `position`/`distance` come back in the working
  unit, and the `camera_create` description names it. A centimetre scene keeps
  its old numbers and 0.1 cm rounding; other units report no coarser than
  0.1 cm.
  Broken version: 0.7.0 and earlier; fixed version: 0.8.0.
  Evidence:
  `tests/test_maya_scene_module.py::TestCameraShotUnits::test_metre_scene_frames_the_target`,
  `tests/test_maya_scene_module.py::TestCameraShotUnits::test_metre_scene_adds_the_target_offset`,
  `tests/test_maya_scene_module.py::TestCameraShotUnits::test_centimetre_scene_output_is_unchanged`,
  `tests/test_maya_scene_module.py::TestCameraShotUnits::test_inch_scene_is_no_coarser_than_cm`,
  `tests/test_maya_scene_module.py::TestCameraShotUnits::test_aim_fallback_aims_in_both_units`.
- **World bounding boxes match Maya's own for the reported cases, and zone
  geometry reports the working unit it declares (#266, Refs #263, Refs #31,
  Refs #177)** —
  `_world_bbox()` multiplied `MFnDagNode.boundingBox` by the inclusive matrix,
  but on a transform that box is already in parent space (it carries the
  node's own translate/rotate), so every node's transform landed twice: a
  100 cm cube at (200, 50, 300) came back at 350..450 instead of 150..250, and
  a 45° rotation measured 200 wide instead of 141.421. Transform paths now use
  `exclusiveMatrix()` and shape paths keep `inclusiveMatrix()`, told apart by
  `dag.hasFn(kTransform)`. The same helper fixes `scene_snapshot`'s `b` field
  and `scene_assert`'s `bbox_min`/`bbox_max`, which reported parent-space boxes
  next to a world position. `get_zone_geometry()` now converts OpenMaya
  centimetres to the working unit it declares, so a metre scene no longer
  feeds sizes 100x too large into `scene_plan(recommend_assets=True)`.
  Reading the cached box cannot un-rotate it: a rotation above the node can
  only over-approximate, so the result is exact for every case in the issue
  (translate-only chains, and box-shaped geometry) and conservative for
  rotated geometry that does not fill its own box.
  Broken version: 0.7.0 and earlier for the double transform, the zone
  geometry read is unreleased; fixed version: 0.8.0.
  Evidence:
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_translate_is_applied_once`,
  `tests/test_maya_scene_module.py::TestReportedBoxIsWorldSpace::test_scene_graph_reports_the_world_box_of_a_nested_object`,
  `tests/test_maya_scene_module.py::TestWorldBboxMatchesExactBox::test_rotation_gives_the_same_extents_as_the_exact_box`,
  `tests/test_zone_geometry_module.py::TestZoneGeometry::test_sizes_are_in_the_working_unit_the_result_declares`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_zone_bbox_metres_fields_match_the_geometry`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_zone_bbox_metres_fields_in_a_metre_scene`,
  `docs/evidence/probes/probe-266-world-bbox-units-gui-maya2024.json`,
  `docs/evidence/probes/probe-266-fivezone-recommendations-gui-maya2024.json`.

- **Query payloads label the working unit and now report lengths in it
  (#271, Refs #266)** —
  `scene_snapshot`, `scene_measure` and `scene_inspect` read lengths from
  OpenMaya, which always returns internal centimetres, but printed them next
  to the unit `currentUnit` names. A metre scene therefore showed 130 for a
  1.3 m door. Every reported length now converts once, before rounding:
  object positions, box corners, sizes, measure distances/gaps/overlaps,
  neighbor distances, full-detail vertex positions and zone centers/boxes.
  `scene_validate`'s `min_clearance` keeps its internal-centimetre rule values
  and reports `actual` in the same centimetres. Centimetre scenes keep their
  exact previous numbers.
  Broken version: 0.7.0 and earlier; fixed version: 0.8.0.
  Evidence:
  `tests/test_maya_scene_module.py::TestWorkingUnitLengths::test_scene_graph_reports_working_unit_lengths`,
  `tests/test_maya_scene_module.py::TestWorkingUnitLengths::test_measure_modes_convert_every_length`,
  `tests/test_maya_scene_module.py::TestWorkingUnitLengths::test_full_detail_vertex_positions_follow_the_working_unit`,
  `tests/test_maya_scene_module.py::TestWorkingUnitLengths::test_zone_map_display_units_scales_boxes`,
  `tests/test_maya_scene_module.py::TestConstraints::test_min_clearance_keeps_centimetre_thresholds_in_a_metre_scene`,
  `tests/test_maya_scene_module.py::TestConstraints::test_min_clearance_keeps_precision_below_the_display_rounding`,
  `tests/test_scene_tools_json.py::TestToolWorkingUnitOutput::test_scene_snapshot_json_uses_working_unit`,
  `tests/test_scene_tools_json.py::TestToolWorkingUnitOutput::test_scene_inspect_json_uses_working_unit`,
  `tests/test_scene_tools_json.py::TestToolWorkingUnitOutput::test_scene_inspect_cos_names_a_converted_unit`,
  `tests/test_scene_tools_json.py::TestToolWorkingUnitOutput::test_scene_inspect_rebuilds_neighbor_distances_after_a_unit_change`,
  `tests/test_scene_tools_json.py::TestToolWorkingUnitOutput::test_scene_inspect_zone_json_uses_working_unit`,
  `tests/test_cos_formatter.py::TestFormatInspectCos::test_metre_inspect_names_the_unit`,
  `tests/test_cos_formatter.py::TestFormatZoneMapCos::test_converted_zone_names_the_unit`.

- **`scene_plan` recommendations no longer drop candidates against a partially measured zone envelope (#262, Refs #31, Refs #177)** —
  when a zone's bounding box is built from partially measured objects
  (`unmeasured_count > 0`, `target.measurement="partial_zone_envelope"`), models
  whose valid dimensions exceed the measured envelope are now returned in
  `unverified_candidates` with `size_status="unverified"` and
  `reason_code="zone_envelope_incomplete"` instead of being silently discarded;
  the real zone extent is unknown, so "obviously too large" cannot be concluded.
  Models fitting the measured envelope keep `size_status="pass"` with a
  match reason that states the envelope only bounds measured objects, and
  clearance/collision stay unverified. Complete envelopes keep the previous
  exclusion; explicit-object three-axis tolerance is unchanged; fully
  unmeasurable zones are still skipped without searching.
  Broken version: unreleased (introduced with the still-unreleased
  recommendations feature, never shipped); fixed version: 0.8.0.
  Evidence:
  `tests/test_asset_recommendation.py::TestPartialZoneEnvelopeCandidates::test_partial_zone_keeps_model_larger_than_measured_bbox_as_unverified`,
  `tests/test_asset_recommendation.py::TestPartialZoneEnvelopeCandidates::test_complete_zone_still_excludes_model_larger_than_bbox`,
  `tests/test_asset_recommendation.py::TestPartialZoneEnvelopeCandidates::test_partial_zone_fitting_model_passes_without_claiming_full_space`.

### Added

- **`scene_plan` recommendations run off the event loop under a 5s soft time budget with offline circuit-breaking and corrupt-metadata guards (#220, Refs #31)** —
  `_recommend_for_plan` now runs synchronous Poly Haven index search inside a
  daemon worker thread under a 5-second monotonic soft deadline (`DEFAULT_RECOMMEND_BUDGET_S`),
  forwarding remaining time as HTTP `timeout`, stopping new queries cleanly once
  exhausted (`truncation.budget=true`, `budget_exhausted`), and never claiming to
  force-kill an already-running thread. Search reuses `polyhaven._index_cache`
  (`SEARCH_INDEX_TTL_S=300`), so a warm cache stays `status="ok"` offline, while
  shared-index failures (`network_unavailable`, `http_error`, `bad_response`,
  `download_too_large`, `url_not_allowed`) circuit-break the pass cleanly on
  first failure instead of repeating redundant requests. Corrupt `/assets` JSON,
  non-string tags/categories/ids, bool polycounts, and huge integer dimensions
  that overflow `float` are tolerated without affecting `scene_plan`'s own
  fields; `auto_fix=True` still finishes before fresh zone geometry is read; and
  `docs/threat-model.md` removes the stale duplicate `scene_plan` row while
  recording the worker-thread / soft-budget boundary. Evidence:
  `tests/test_asset_recommendation.py::TestBudgetCircuitBreakerAndCorruptMetadata::test_timeout_forwards_remaining_budget_and_stops_when_exhausted`,
  `tests/test_asset_recommendation.py::TestBudgetCircuitBreakerAndCorruptMetadata::test_network_unavailable_circuit_breaks_later_queries_and_zones`,
  `tests/test_asset_recommendation.py::TestBudgetCircuitBreakerAndCorruptMetadata::test_corrupt_asset_metadata_never_crashes_screening`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_search_runs_in_worker_thread_without_blocking_event_loop`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_index_cache_cold_vs_hot_and_offline_via_real_polyhaven`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_auto_fix_runs_before_zone_geometry_read_and_screens_post_fix`,
  `tests/test_scene_tools_json.py::TestRecommendAssetsTargetAndSizing::test_security_pipeline_audit_envelope_and_no_download_import`,
  `tests/test_polyhaven.py::TestSearch::test_corrupt_tags_categories_and_asset_ids_never_crash_search`.

- **The mypy gate fails closed on untrustworthy execution** — the mypy CI job
  now runs `.github/scripts/run_mypy_gate.py` instead of piping mypy straight
  into the baseline filter. (Update #258: that baseline and its filter were
  later retired; the baseline-file guard and the filter no longer exist, and a
  well-formed error report is a hard red. The text below is the #226 record.)
  The gate classifies mypy's exit code instead of
  thresholding it, requires a well-formed report on both the clean and the
  error branch (empty or garbage output is red even when the baseline was empty —
  the hole #214 measured, where the old pipe returned success for `fix 0 /
  new 0`), cross-checks the summary's error count against the report body,
  compares mypy's `checked` count against a live enumeration of
  `src/**/*.py` so an excluded module is red while a legitimately added module
  needs no gate edit, and fails closed on a weakened strict trio. The baseline
  filter ran on both branches, so its nonzero
  "resolved violations" exit forced a baseline sync when the historic
  errors were fixed. mypy is invoked with `--config-file pyproject.toml`, so
  it reads the same configuration the strict guard audits rather than an ini
  file that out-prioritizes it; a `mypy: error` on stderr is a config fault
  even with a healthy exit code.
  Fault verdicts carry the exit code and stderr as evidence.
  The check requires `strict`, `warn_unused_ignores` and
  `warn_unused_configs` in `[tool.mypy]`; retiring the baseline took a gate
  edit, not a file deletion, and #258 made that edit. Limits: the guard enforces a
  WHITELIST on the first `[tool.mypy]` table — only the trio plus
  `python_version` may appear (four review rounds found one weakening key
  after another: strict sub-flags, `ignore_errors`, `disable_error_code`,
  `semantic_analysis_only`), and mypy overrides tables plus the baseline
  filter's own `[tool.mypy-baseline]` section are refused outright — a broad
  ignore mypy actually uses stays a review decision, and a wholesale faked
  report with a consistent `checked` count is beyond this layer. Details:
  `docs/ci-wiring.md`. Evidence:
  `tests/test_run_mypy_gate.py::test_empty_report_with_zero_exit_is_red`,
  `tests/test_run_mypy_gate.py::test_garbage_report_with_error_exit_is_red`,
  `tests/test_run_mypy_gate.py::test_an_excluded_module_is_red`,
  `tests/test_run_mypy_gate.py::test_removing_strict_is_red`,
  `tests/test_run_mypy_gate.py::test_a_well_formed_type_error_report_is_red`,
  `tests/test_run_mypy_gate.py::test_cli_green_control_runs_real_mypy_over_this_repo`.
- **`scene_plan` recommendations cover all 7 built-in zones with word-level filtering, dedup, and rank-band ordering (#218)** —
  `ZONE_SEARCH_QUERIES` now maps `entrance` (`door`, `sign`), `display`
  (`shelf`, `counter`, `showcase`, `podium`), `furniture` (`chair`, `table`,
  `sofa`, `bench`), and `lighting` (`lamp`, `light`), while `shell`, `ip_core`,
  and `path` stay disabled with zero search calls. Hits pass a normalized
  word-level check across id, name, tags, and categories (excluding substring
  false positives such as `sign` matching `design`), deduplicate per zone
  keeping all `matched_queries` and `best_source_rank`, and sort eligible
  candidates ahead of `unverified_candidates` by rank band (`1–5`, `6–10`,
  `11–20`), size difference, `best_source_rank`, and `asset_id`. Output caps at
  3 per zone and 12 per scene with `search` / `output` truncation flags in
  both JSON and CoS, while `recommend_assets=False` remains byte-identical.
  Evidence:
  `tests/test_asset_recommendation.py::TestZoneTable::test_all_four_recommendable_zones_search_their_mapped_queries`,
  `tests/test_asset_recommendation.py::TestUnitsAndScreening::test_word_level_check_rejects_substring_false_positives`,
  `tests/test_asset_recommendation.py::TestDedupAndOrdering::test_same_asset_across_queries_is_deduped_keeping_all_matched_queries`,
  `tests/test_asset_recommendation.py::TestDedupAndOrdering::test_sort_order_rank_band_then_size_diff_then_best_rank_then_id`,
  `tests/test_asset_recommendation.py::TestDedupAndOrdering::test_whole_scene_cap_of_twelve_across_all_zones`,
  `tests/test_scene_tools_json.py::TestRecommendAssets::test_seven_zones_dedup_word_filter_and_cos_through_scene_plan`.

- **Key CI jobs have a wiring check** — missing, skipped or non-blocking
  lint/mypy/pytest jobs and broken `ci` summary wiring now fail a local check.
  Limits and local commands: `docs/ci-wiring.md`. Evidence:
  `tests/test_check_ci_wiring.py::test_a_missing_mypy_and_its_aggregate_need_is_red`,
  `tests/test_check_ci_wiring.py::test_findings_are_blocking_with_no_opt_out`.

- **`scene_plan` can recommend Poly Haven models for the furniture zone** —
  the new opt-in `recommend_assets=True` flag reads fresh zone geometry,
  searches the models index for "chair", and screens the hits against the
  zone's world-axis bounding box as an upper size limit only (no clearance
  or collision claims). The plan itself never changes: a search or network
  failure becomes a structured `offline` note, empty or unmeasurable zones
  are skipped without a request, and an asset without usable dimensions
  lands in `unverified_candidates` instead of passing. The search runs on
  the host — on the calling loop for now; the worker thread and the
  5-second soft budget land together with T4 — and sends nothing but the
  query word plus index parameters — no objective, object names, DAG paths,
  or sizes; and nothing is downloaded or imported. With the flag off (the
  default), JSON
  and CoS output are byte-identical and nothing extra is fetched. The
  annotation matrix gains an honest openWorld hint for `scene_plan`; the
  tool count stays at 25. T1 scope: the furniture zone with the single
  query "chair" (#217); the other zones, dedup, and full ordering are T2.
  Evidence:
  `tests/test_scene_tools_json.py::TestRecommendAssets::test_enabled_json_attaches_recommendations_and_keeps_the_plan`,
  `tests/test_scene_tools_json.py::TestRecommendAssets::test_search_failure_reports_offline_and_keeps_the_plan`,
  `tests/test_scene_tools_json.py::TestRecommendAssets::test_default_call_never_searches_and_omits_the_section`,
  `tests/test_asset_recommendation.py::TestSearchContract::test_search_gets_the_mapped_queries_and_limit_only`,
  `tests/test_asset_recommendation.py::TestCapsAndOrder::test_per_zone_cap_is_three_with_output_truncation`,
  `tests/test_pipeline.py::TestToolAnnotations::test_scene_plan_stays_write_class_with_open_world`.
- **Unsaved changes are visible in `scene_snapshot`** — the CoS header now always
  ends with `MODIFIED=y|n`, and `scene_snapshot(format="json")` reports the same
  fact as the top-level `scene_modified` field. The value is Maya's own flag for
  the whole scene, read again on every call rather than taken from the
  object-list cache; changes made through this server's own tools count too, so
  it says whether anything changed, never who changed it. No tool refuses to run
  because of the flag's value; if Maya cannot report it, the call errors instead
  of claiming a clean scene. Evidence:
  `tests/test_scene_tools_json.py::TestSceneModifiedFlag::test_cached_object_list_does_not_hide_a_later_change`,
  `tests/test_scene_tools_json.py::TestSceneModifiedFlag::test_cos_header_writes_the_flag_in_both_states`,
  `tests/test_cos_formatter.py::TestFormatSceneCos::test_modified_flag_reads_y_when_the_scene_changed`.
- **`scene_rollback` says whether the scene had unsaved changes before the
  switch** — the result now carries `scene_modified_before`, read fresh (never
  from the cache) from the same Maya flag `scene_snapshot` reports. The read
  happens just before the rollback is asked for and before any file is opened;
  after the open that flag describes the checkpoint, not the scene it replaced.
  The value never decides anything: `discard_current_state` keeps its old
  meaning, a changed scene and a clean scene take the same path, and the copy
  written before the switch is unchanged with its path still in
  `safety_snapshot`. The one new failure is Maya refusing to answer that
  question: the call then errors with nothing opened, rather than printing a
  made-up "clean". The read is its own round trip, so when two rollbacks for one
  session overlap, the value describes the scene as it was at that read, which
  may be a scene the other call already replaced; the rollback itself takes the
  same steps either way. Evidence:
  `tests/test_scene_tools_json.py::TestRollbackSceneModifiedBefore::test_changed_scene_reports_true_and_writes_the_copy`,
  `tests/test_scene_tools_json.py::TestRollbackSceneModifiedBefore::test_clean_scene_reports_false`,
  `tests/test_scene_tools_json.py::TestRollbackSceneModifiedBefore::test_the_object_cache_never_hides_a_later_change`,
  `tests/test_scene_tools_json.py::TestRollbackSceneModifiedBefore::test_discard_flag_does_not_move_the_reported_state`,
  `tests/test_scene_tools_json.py::TestRollbackSceneModifiedBefore::test_an_unreadable_flag_stops_before_anything_opens`,
  `tests/test_checkpoint_rollback.py::TestRollback::test_the_unsaved_flag_never_gates_a_read_back`.
- **Plain-language glossary plus a local checker for the words it retires** —
  `GLOSSARY.md` now gives every term one plain sentence and an `_Avoid_:` line
  naming the words it replaced, and `tools/check_plain_language.py` reads those
  lines and reports prose uses with file and line. The checker reads tracked
  prose (Markdown outside code blocks and code spans, Python comments and
  docstrings, `#` comment lines in TOML/YAML) and skips the records the
  cleanup must not rewrite: the historical shelf under `docs/reference/`,
  `docs/evidence/`, released `CHANGELOG` sections, the derived `llms.txt`,
  `GLOSSARY.md` itself, the security-audit artifacts, and
  the showcase image generators under `.github/assets-src/`. It is not a CI
  gate and has no gate-registry entry; only its tests run in the suite. Evidence:
  `tests/test_check_plain_language.py::test_an_active_doc_with_an_old_word_fails`,
  `tests/test_check_plain_language.py::test_a_historical_path_with_the_same_word_is_skipped`,
  `tests/test_check_plain_language.py::test_a_clean_doc_passes`,
  `tests/test_check_plain_language.py::test_the_real_repo_loads_the_glossary_and_skips_the_records`.
- **Internal zone-geometry read for the later `scene_plan` recommendation pass** —
  the `_mcp_scene` module now carries `get_zone_geometry()`, returning
  the existing zone boxes plus per-object world sizes. It is a separate file
  inside that module, not a new MCP tool; default `scene_plan` output stays
  unchanged until #177 wires the helper in. Evidence:
  `tests/test_zone_geometry_module.py::TestZoneGeometry::test_multiple_zones_match_the_existing_zone_map`,
  `tests/test_scene_tools_json.py::TestZoneGeometryHostHelper::test_default_scene_plan_bytes_do_not_use_the_helper`.
- **Opt-in `safe_mode` code allowlist for the code-bearing tools** — `MAYA_MCP_SAFE_MODE=1`
  makes `execute_code` and `write_module` reject imports outside the v1 allowlist
  with `[safe_mode_rejected]` before dispatch; the rejection is recorded as
  `rejected` with the triggering rule id, and the suggestion points at typed
  tools or unsetting the flag. Default off, and the flag is standalone (not a
  `MAYA_MCP_DISABLE_*` member), so DISABLE still removes tools from `tools/list`
  before safe_mode narrows what remains. The response disclosure lands in a
  follow-up ticket. Evidence:
  `tests/test_pipeline.py::TestSafeModeGate::test_unsafe_import_rejected_before_dispatch`.
- **Full deny-by-default `safe_mode` rule matrix** — the code allowlist now also
  rejects syntax constructs outside the v1 node allowlist (`with`, `raise`,
  `assert`, `del`, `global`/`nonlocal`, `yield`, `await`, `async`, `match`),
  references to the denied builtin names (`open`, `eval`, `exec`, `compile`,
  `__import__`, `globals`, `locals`, `vars`, `getattr`, `setattr`, `delattr`,
  `input`, `breakpoint`, `help`, `id`, `super`), `__builtins__` references, and
  any `__x__` attribute access (the `().__class__.__base__.__subclasses__()`
  family, including the `from x import __path__` spelling), each under its own
  `safe-mode-*` rule id. `def`/`class`/`lambda` bodies are walked under the
  same rules recursively. Catches slips, not a boundary. Evidence:
  `tests/test_security.py::TestScanSafeModeCode::test_allowlisted_constructs_pass`,
  `tests/test_pipeline.py::TestSafeModeGate::test_rule_matrix_rejects_before_dispatch`.

### Changed

- **The strict-mypy baseline is gone; the type check is a plain zero-error gate
  (#258)** — the raw strict run over `src/` exits 0 (`Success: no issues found
  in 34 source files`) with the strict trio and the full live scope unchanged,
  so the empty historical baseline file and the `mypy-baseline` dependency were
  deleted. `run_mypy_gate.py` no longer requires a baseline file and no longer
  runs a filter: a well-formed report carrying any type error is a hard
  `type_fault` red, while the empty/garbage report, scope and config guards
  stay. The CI job keeps the name `mypy baseline gate` because the recorded
  branch-protection setting pins that required-check context (last read
  2026-11-14; the current value was not re-verified). The closing measurement
  and the #222 criteria mapping are in
  `docs/reference/mypy-baseline-retirement-258.md`.
  Evidence:
  `tests/test_run_mypy_gate.py::test_a_well_formed_type_error_report_is_red`,
  `tests/test_run_mypy_gate.py::test_a_clean_run_is_green`,
  `tests/test_run_mypy_gate.py::test_cli_green_control_runs_real_mypy_over_this_repo`,
  `docs/reference/mypy-baseline-retirement-258.md`.

- **One light payload for the aesthetic and review paths (#276)** —
  `analyze_aesthetics()` and `scene_review()`'s lighting check read the same
  Maya light attributes but built two dicts: 13 fields for the aesthetic
  engine, 7 for the review. They now call one builder in
  `scene_light_module.py`, so a field added for one reaches the other and the
  two cannot drift. The review path gains the shape fields it used to drop,
  reports world position rounded to 0.1 as the aesthetic path already did, and
  treats a light with neither shadow attribute as shadowing rather than not.
  It queries the light transform by its full path instead of the short name.
  Evidence:
  `tests/test_scene_light_module.py::TestOneSharedPayload::test_both_consumers_call_the_shared_builder`,
  `tests/test_scene_light_module.py::TestOneSharedPayload::test_the_payload_carries_every_field_for_every_light_type`,
  `tests/test_scene_light_module.py::TestOneSharedPayload::test_a_light_without_shadow_attributes_counts_as_shadowing`,
  `tests/test_maya_scene_module.py::TestSceneReviewLightingPayload::test_review_lighting_score_and_subscores`.

- **Scene and workflow terms now say what they mean** — group 1 of the
  plain-language pass (#188): `ICEV`, `看图复查`, `scene_snapshot`, `CoS`,
  `Zone`, `命名规则`, `scene_review`, `自定义检查项`, `场景存档`, `读档` and
  `临时存档` are rewritten in plain words in both READMEs, the two skill
  cards, `docs/` prose, the `server.py` instructions, tool descriptions and
  error strings. Wording for the call record and for the later groups' terms
  was left out of that pass.
  Two claims that contradicted the code are
  fixed: `scene_checkpoint` is described as writing a `.ma` file to disk under
  `checkpoints/` (it used to be described as living only in Maya's memory),
  and the zone text now names `get_zone_map()`'s 7 built-in zones instead of
  the 9 the glossary used to claim. No public tool name, function name,
  parameter name or error code changed; `llms.txt` was regenerated, not
  hand-edited. Evidence:
  `tests/test_checkpoint_rollback.py::TestRollback::test_rollback_missing_snapshot`,
  `tests/test_checkpoint_rollback.py::TestRollback::test_rollback_corrupt_snapshot`,
  `.github/scripts/check_llms_txt.py::render`.
- **Connection and injection terms now say what they mean** — group 2 of the
  plain-language pass (#189): `入口端口`, `工作端口`, `临时文件注入`,
  `asset_descriptor`'s handover sheet, `新模块的三条门槛`,
  `同一个注入模块里的单独文件`, `模块清理约定`, `端口类型探测`,
  `免探测端口名单` and `两套 Python 环境` are rewritten in plain words in
  code comments and docstrings, the session-lifecycle guide, `docs/threat-model.md`,
  `CONTRIBUTING.md`, `AGENTS.md`, the `[Unreleased]` lane and the connection
  section of both READMEs. The later groups' terms are untouched. One visible
  string changed wording only: a port that is not Python now says the helper
  cannot be injected there; its error type, code and control flow are unchanged,
  and the test that pins the message moved with it. No public tool name,
  function name, parameter name or error code changed. `llms.txt` was not
  hand-edited: no tool description changed, and the generator reports it still
  matches the registry. Evidence:
  `tests/test_session_manager.py::TestNonPythonExemption::test_probe_mel_port_marks_exemption`,
  `tests/test_session_manager.py::TestNonPythonExemption::test_exemption_lifts_when_port_stops_listening`,
  `tests/test_client.py::TestDetectPortType::test_mel_port_answers_0`,
  `tests/test_client.py::TestDetectPortType::test_probe_exception_is_unknown`,
  `tests/test_module_teardown.py::TestCreateModuleTeardown::test_teardown_called_and_resources_closed`.
- **Security terms now say what they mean** — group 3 of the plain-language
  pass (#190): `可信调用方`, `防手滑措施`, `调用记录`, `自动维护的代码块`,
  `safe_mode`'s description, `影响范围` and `被带偏的代理` are rewritten in
  plain words in both READMEs, `SECURITY.md`, the threat model, the error-code
  guide, the ICEV workflow card, code comments and docstrings, and the tests
  that describe them. The earlier and later groups' terms are untouched. A
  handful of operator-visible strings changed wording only, with no change to
  codes, fields or control flow: `maya_setup_guide`'s confirm hint, the
  fallback install guide and the agent guide now say "managed block" or
  这段代码块 where they used the retired word for that block, and the asset
  polycount suggestion says the decision is written to the call record instead
  of "audited". No public tool name, function name,
  parameter name or error code changed. `llms.txt` was not hand-edited:
  `check_llms_txt.py --write` reports the registry already matches, because no
  tool description's first sentence changed. Evidence:
  `tests/test_pipeline.py::TestStrictPolicyMode::test_read_only_surface_is_unaffected`,
  `tests/test_pipeline.py::TestSafeModeGate::test_rule_matrix_rejects_before_dispatch`,
  `tests/test_polyhaven.py::TestGuards::test_url_whitelist_rejects_foreign_host`,
  `tests/test_security.py::TestAuditDualWrite::test_failed_write_still_logs_and_recovers`.
- **Engineering and CI terms now say what they mean** — group 4 of the
  plain-language pass (#191): `假 Maya 测试层`, `真机 Maya 测试`,
  `改完复原`, `两种出错返回`, `需要人确认的事`, `只降不升的预算`,
  `只减不增的检查`, `暂时没接上的代码`, `人工验收清单`, `真机 cmds 清单`,
  `单文件大模块`, `统一入口` and `Boundary: 一句` are rewritten in plain
  words in `AGENTS.md`, `CONTRIBUTING.md`, `docs/testing.md`,
  `docs/threat-model.md`, `docs/visual-callform-matrix.md`,
  `docs/guide/error-codes.md`,
  `docs/upstream-issue-status.md`, `docs/upstream-issue-response-drafts.md`,
  the CI script comments and messages, the CI workflow step names, the
  pre-commit comments, `pyproject.toml` comments and marker descriptions, and
  the comments and docstrings in `src/` and `tests/` that describe them.
  Behaviour is unchanged: no public tool name, function name, parameter name,
  error code, file name, gate id or pytest marker changed. Four CI message
  strings were reworded: three where no test pinned the text, and the
  derivation-floor message, whose test moved with it.
  `llms.txt` was not hand-edited: no tool description's first sentence
  changed, and the generator reports it still matches the registry. Evidence:
  `tests/test_check_monolith_budget.py::test_repo_monolith_within_budget`,
  `tests/test_check_ruff_budget.py::test_below_budget_passes_ratchet_hint`,
  `tests/test_presence_baseline.py::test_stub_cmds_functions_exist_in_real_maya`.
- **Defect record #115 no longer reads as open work** — the fix had landed as
  `2f8d51e` (PR #138, merge `894f6ae`) while the ticket stayed open, because
  the closing keyword lived in the child ticket's body and never reached a
  pull-request description; #115 now carries an evidence comment naming that
  merge commit and pull request, the recurrence cause, and the regression
  nodes behind each of its six cases, and is closed as completed. The
  original body stays byte-identical — the correction is the record, not the
  prose. Evidence — the six nodes tabulated in that comment:
  `tests/test_validator_module.py::TestRegistration::test_a_strip_that_raises_is_answered_not_escaped`,
  `tests/test_validator_module.py::TestRegistration::test_a_family_strip_that_raises_is_answered_not_escaped`,
  `tests/test_validator_module.py::TestRegistration::test_truthiness_of_a_stripped_name_is_answered_not_escaped`,
  `tests/test_validator_module.py::TestRegistration::test_a_severity_whose_equality_raises_is_answered_not_escaped`,
  `tests/test_validator_module.py::TestRegistration::test_a_weight_whose_float_raises_an_ordinary_exception_is_answered`,
  and `tests/test_validator_module.py::TestRegistration::test_the_echoed_message_is_plain_str`.
- **The stale-doc-line rule points at a table that exists** — the house rule
  sent readers to a glossary entry (「文档传播矩阵」) that no commit of
  `GLOSSARY.md` ever carried; it now points at the cross-module dependency
  table in the same document — the real propagation matrix — instead of
  growing the glossary to satisfy a workflow rule. Evidence:
  `3a8bc13:CONTRIBUTING.md:24`.
- **The session-lifecycle anchor claim now says what is true** — the rule
  file called `docs/guide/session-lifecycle.md` machine-verified while the
  page itself says no machine checks it and the checker that once did left
  with the governance layer; the row now states that the page is prose, its
  eight `path::symbol` anchors are hand-maintained, no gate resolves them,
  and all eight currently resolve — a declaration, not a check. Evidence:
  `3a8bc13:CONTRIBUTING.md:51`.
- **The gate registry header no longer describes classes and fields the file
  does not carry** — its note claimed five bound classes, a
  warning-to-blocking flip condition and a residual-blind-spot disclosure the
  registry does not record; it now describes the bound-classes map its
  entries actually use, the veto standing and pin obligation each class
  carries, and the places disclosures actually sit (the per-entry exemption
  field and the notes some entries carry). The two checker docstrings that
  attributed that disclosure to the registry now attribute it to the checkers
  themselves. Evidence: `dfbc572:.github/gate-registry.yaml:3`,
  `dfbc572:.github/scripts/check_gate_registry.py:53`,
  `dfbc572:.github/scripts/check_doc_claims.py:30`.
- **The real-Maya runbook says which artifact paths it actually holds** — the
  per-frame `Artifact Destination` fields named probe files that git has
  never held at any commit, so a maintainer running the manual frame by frame
  went looking for blobs that do not exist; a front-matter banner now states
  that those paths record the naming planned at the time, names the probe
  files that did land, and points at the record that holds the window's real
  evidence (`docs/evidence/real-maya-window-2026-09-30.md`). The body —
  acceptance cards, expectations, escape hatches — stays untouched.
  Evidence: `b5e35cf:docs/reference/real-maya-runbook.md:9`.
- **The upstream-status page says it is hand-maintained** — the header
  claimed the table was regenerated from the same facts, but no generator
  exists: nothing under `.github/`, `src/` or `tests/` references the page,
  so nothing keeps it current. The sentence now says hand-maintained;
  ownership and the disclosed fork relationship are unchanged. Evidence:
  `dfbc572:docs/upstream-issue-status.md:10`.
- **The distribution ledger's validation path names a mechanism that exists** —
  the Registry publish section's obligation pointed at row 10 of a
  release-preflight checklist that left with the retired ADR layer and is not
  in this repository; the obligation now pointed at the section's own dated
  publish records — the real carrier, written at each publish — and the
  retired row's provenance was stated once so a reader knows where it went.
  Evidence: `dfbc572:docs/distribution-surfaces.md:58` and
  `dfbc572:docs/distribution-surfaces.md:65`.
- **The documented check commands now run the way CI runs them** — both rule
  files handed contributors commands that come back red when copied:
  `AGENTS.md`'s `&&` chain short-circuits before the type-check once the
  tree's lint findings exit non-zero, and `CONTRIBUTING.md` paired a bare
  lint invocation that exits red with a pipe that swallows the type-check's
  raw non-zero exit. Both now describe the two passes CI actually performs:
  a lint report written without failing the shell, compared against the
  per-rule budget, and a type-check whose raw exit is expected to be
  non-zero, filtered against the baseline with a crash kept red. Evidence:
  `32dad67:AGENTS.md:9` and `3a8bc13:CONTRIBUTING.md:14`.
- **The three budget files are described per file, not as a family** —
  `AGENTS.md` called the ruff, big-file and mypy baselines "regenerated
  archives", which is true of only one of them and contradicted how
  `CONTRIBUTING.md` describes their upkeep; the agent file now states what is
  true: CI reads all three and never writes them, `mypy-baseline.txt` is
  regenerated by its sync tool, and the lint budget and the big-file line cap are
  maintained by hand and may be tightened in the pull request that earns it.
  (The mypy baseline was retired in #258; the agent file now states the
  strict zero-error rule and names the two remaining budget files.)
  Evidence: `32dad67:AGENTS.md:20`.
- **The two developer FIXMEs read as known limitations** — each comment kept
  the reason the current shape exists and stopped promising a refactor: the
  bootstrap source ships as one whole self-contained file because the port
  execs source text on its own, and bootstrap refuses a non-Python port
  because every payload it sends is bare Python. No ticket, owner or schedule
  was opened for either. Evidence:
  `src/maya_mcp_server/bootstrap.py::get_bootstrap_code` and
  `src/maya_mcp_server/client.py::MayaClient::_bootstrap`.

### Removed

- **Three retired documents leave the historical shelf** — group 5 of the
  plain-language pass (#192). `docs/distribution-surfaces.md` was deleted
  after its 2026-10-25 and 2026-10-28 Registry publish records moved to
  `docs/reference/release-prep.md`; the two GLOSSARY entries it cited
  (`收录/叙事双轨` and `收录面三态判置`) never existed and went with the file.
  `docs/reference/audit-r3.txt` and `docs/reference/2026-09-22-audit.md` were
  deleted too: nothing in the tree linked to either. Historical bodies were
  not rewritten — the runbook gained a plain summary above its unchanged body.
  Recovery for each path is `git show bf06a54:<path>`. Evidence:
  `tools/check_plain_language.py` exits 0 with no old words found.
- **Migration-shape gate** — the prose-integrity gate script and its 32-test
  file left together with the gate's registry entry, its CI step, and the
  steering/domain-doc prose that described its two-revision semantics, so the
  registry's set-difference check proves no orphan remains. The gate was
  legislated for a ledger migration that needed a check nothing else covered;
  that migration is finished and its ticket is closed, and the gate's own
  legislation carried an expiry condition nobody acted on. CI step names no
  longer carry ledger ids either — the registry checker identifies a gate by
  the script path in its `run:` line, not by the step name.

### Fixed

- **A hostile `str` subclass can no longer escape the custom-validator
  registration guards as a raw exception** — every caller-defined hook the
  guards run (`strip()` on `name` in both calls, `strip()` on `family`, the
  truthiness test on a stripped `name`, the `__eq__` the severity membership
  test asks for, `__float__` on `weight` raising an ordinary exception) is
  answered with the refused-argument envelope it already owns, and `message`
  is stored as plain `str` the same way as `name` and `family`. That last
  part is caller-visible: a `str` subclass handed in as `message` comes back
  from `list_validators()` and the `custom` rows as plain `str`, not the
  caller's subclass. A `BaseException` from a hook still propagates, the same
  stance as the predicate isolation. Broken version: 0.7.0; fixed version:
  [Unreleased]. Evidence:
  `tests/test_validator_module.py::TestRegistration::test_a_strip_that_raises_is_answered_not_escaped`
  and `tests/test_validator_module.py::TestRegistration::test_the_echoed_message_is_plain_str`.
- **`docs/guide/error-codes.md` no longer cites a checker that cannot run** —
  the page's anchor section named the `test_check_d207_gates.py` checker
  class that left with the governance layer as the mechanism resolving its
  node IDs against the tree, so the page cited a check that collects zero
  tests as its own proof. The section now states what is true: the page is
  hand-maintained, no gate resolves its anchors, and it sits outside the
  doc-claims gate's surfaces — the same ruling the rule files already carry.
  Every anchor node the page names still collects and passes. Broken version:
  0.7.0; fixed version: 0.8.0. Evidence — the 11 nodes pinning the
  page's 12 codes, each collectible and passing:
  `tests/test_security.py::TestErrorCodeContract::test_base_pipeline_error_carries_pipeline_error`,
  `tests/test_pipeline.py::TestPipelineValidation::test_bad_session_key_rejected`,
  `tests/test_pipeline.py::TestPipelineRateLimit::test_write_bucket_smaller_than_read`,
  `tests/test_pipeline.py::TestPipelinePatternScan::test_code_os_system_blocked`,
  `tests/test_session_manager.py::TestCodedSessionErrors::test_no_sessions_raises_coded`,
  `tests/test_security.py::TestErrorCodeContract::test_server_not_ready_before_lifespan_init`,
  `tests/test_visual_tools.py::TestInjectionAndGates::test_headless_channel_short_circuits`,
  `tests/test_visual_tools.py::TestPreviewContract::test_host_nonempty_gate`,
  `tests/test_visual_tools.py::TestPreviewContract::test_bad_base64_raises_capture_invalid`,
  `tests/test_pipeline.py::TestStrictPolicyMode::test_arbitrary_flag_denies_every_dangerous_tool`,
  `tests/test_security.py::TestErrorCodeContract::test_every_error_class_renders_its_own_code_prefix`.
- **`docs/guide/session-lifecycle.md` no longer presents the deleted
  `docs/adr/` directory as a governing authority** — the page derives its
  authority from code and issue #97 instead, cites pytest nodes that collect
  and pass rather than the node deleted along with its class, and its anchor
  paragraph is a complete sentence whose stated count (eight `path::symbol`
  anchors) matches the bullets listed. Broken version: 0.7.0; fixed version:
  [Unreleased]. Evidence:
  `tests/test_session_manager.py::TestPruneDeadSessions::test_prune_removes_dead_sessions`
  and `tests/test_session_manager.py::TestStartStop::test_stop_disconnects_sessions`
  collect and pass against the tree the page now points at.
- **The rule files no longer call `docs/guide/error-codes.md` derived or
  gated** — the generator that produced the page was retired and the page
  stays hand-maintained prose, so `AGENTS.md` and the CONTRIBUTING
  change-impact table dropped it from the derived-surfaces lists, and the
  strict-policy row no longer claims undocumented error codes fail a gate
  that does not exist. Evidence:
  `tests/test_check_doc_claims.py::test_rule_files_do_not_call_error_codes_derived`
  and `tests/test_check_doc_claims.py::test_the_real_repo_is_clean`.
- **The TDQS exemption register holds no entries** — all 12
  `coverage_exemptions` rows carried `due: 0.7.0` while the project version is
  0.7.0, so the gate emitted 12 ripe-exemption warnings and any version bump,
  for any reason, would have turned all 12 into errors at once. Every annotated
  tool now carries a full disclosure entry in
  `.github/tdqs-elements.yaml::tools` instead of an exemption: the 11 of those
  12 that sit in a sibling family also gained a one-way `Boundary:` line naming
  only siblings from that family, and `scene_export` gained the single element
  its signature derives and no new prose. `session_prerequisite` was not
  asserted for the four tools that take no `session_key`.
  Broken version: 0.7.0 (the release landing on the deadline — the register was
  ripe, not yet expired, and the defect was the deadline itself); fixed
  version: [Unreleased].
  Evidence: `tests/test_check_tdqs_disclosure.py::test_live_coverage_floor_holds`,
  `tests/test_check_tdqs_disclosure.py::test_derivation_baseline_is_the_observed_legacy_set`.

## [0.7.0] - 2026-10-28

Truth-repair release plus one additive capability. The repository's own
records now match what the tree holds: the governance teardown is recorded,
retired paths are annotated rather than rewritten, and bare ledger ids no
longer appear in `src/`, `.github/scripts/` or `AGENTS.md`. `scene_review`
gains a session-scoped custom-validator API with a separate score, so the
built-in 0-100 stays comparable; the tool set is unchanged.

### Added

- **Version-consistency gate (D-207 ⑨)** —
  `check_version_consistency.py` asserts pyproject == `__init__.__version__` ==
  `server.json` (the mcp-publisher manifest) == the `llms.txt` version field,
  and compares the CHANGELOG's newest released section against pyproject
  directionally: it deliberately TOLERATES pyproject running ahead of the
  CHANGELOG while real work sits under `[Unreleased]` — a gate that is always
  red during development gets deleted, and a deleted gate is worse than none.
  Evidence: `tests/test_check_d207_gates.py::TestVersionConsistency::test_all_four_surfaces_agree_today`
  (the class collects 11 tests).

- **Pin registry + consistency gate (D-215)** —
  `.github/gate-registry.yaml` records, for every governance surface in
  `.github/scripts/`, its bound class, where its expectation is derived, which
  pytest nodes pin it, and any exemption. `check_gate_registry.py` enumerates
  the bound set from the filesystem and reports the set difference in both
  directions, so a gate added without being registered goes red. Six rules:
  unregistered bound object, unresolvable pin node or expectation pointer,
  stale registration, `bound_class: gate` with no workflow invoking it
  (veto-power drift), exemption with no `expires|issue` or an expired one, and
  a zero-pin guard for `gate`/`manual_preflight`. Findings are blocking
  (`::error::`, exit 1); the one-observation-period warning phase ended with a
  clean registry. The scope limit lives in `check_gate_registry.py`, which the
  gate-registry step comment in `.github/workflows/ci.yml` points at; it is
  deliberately not mirrored into the registry data file, which is a
  machine-read index. (An earlier version of this entry pointed at a registry
  key that does not exist — the R46 audit caught the phantom pointer.)
  What is machine-checked is **registration discipline, not pin effectiveness** —
  a hollow pin passes every rule, and that residual is disclosed rather than
  papered over.
  Every printed finding names the rule that fired (`R1 unregistered_bound_object`
  and so on, plus `malformed_entry`, `bad_bound_class` and `registry_unusable`
  for the cases the numbered rules do not cover), because the docstring's id column
  was retired in #92 — the printed tag is now the only mapping from a CI line
  back to a rule, and a per-branch pin fails any finding that names none. That
  property holds for registry SHAPE too, not only for registry content: a root
  that parses to a list or a number, or an entry that is not an object, used to
  die on `data.get` and exit through an untagged traceback. Both are now tagged
  rows (`registry_unusable` / `malformed_entry`), and the entry case keeps
  adjudicating the valid rows beside it.
  Evidence: `tests/test_check_gate_registry.py::test_the_real_registry_is_clean`,
  `tests/test_check_gate_registry.py::test_every_finding_names_the_rule_it_fired`,
  `tests/test_check_gate_registry.py::test_a_shape_valid_registry_that_is_not_an_object_is_tagged_not_a_traceback`,
  `.github/gate-registry.yaml::entries` (the suite collects 35 tests).

- **Governance constants moved to per-domain spec files (D-214)** —
  `MIN_ADJUDICABLE`/`MIN_TN_PER_ELEMENT`, `llms.txt`'s `LINE_CAP`, the
  append-only `GUARDED` prefixes, the release-appendix `ISSUE` default and the
  liveness probe's `PROTOCOL` revision now live in five `.github/*-spec.yaml`
  files and are derived at load time. Each constant's basis, caliber and
  reversal-test reasoning travels with it. Object-derivable values were
  deliberately left alone — a spec file mirroring object state would just be a
  second source of truth.
  Evidence: `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_min_adjudicable_has_a_provenance_note`,
  `tests/test_liveness_probe_sensitivity.py::test_the_protocol_revision_comes_from_the_spec_file`.

- **Custom `scene_review` validators (#79)** — a studio registers a
  session-scoped rule Maya-side with
  `register_validator(name, predicate, severity="error", weight=1, family="custom", message=None)`
  (with `list_validators()` and `unregister_validator(name)` alongside), and
  the `scene_review` tool reports the run in a separate `custom` section —
  `validators`, `score`, `max_score`, `issues` — with `score` and `max_score`
  in weight points from one denominator. A
  predicate returns `bool` or `(passed, message)`; one that raises is
  recorded as `check_error` and the rest of the review still runs. Same name
  overwrites, so re-registering after a reconnect is the contract: replacing
  the module or restarting Maya clears the registry. The built-in score
  cannot move because the composition lives in the new `validator_module.py`
  fragment as `scene_review_with_validators`, not in the line-capped
  monolith, and `custom` is omitted when nothing is registered, so a report
  from before this feature keeps its exact shape. Public, documented and
  tested, but explicitly pre-1.0: it may break before 1.0, with a changelog
  note. No registration MCP tool and no host-side persistence. The compact
  `cos` view carries its own `CUSTOM:` line for the same reason dropping it
  would give the opposite answer: a summary that omits the studio rules reads
  as those rules having passed.
  Evidence — environment: Python 3.13.13 on Windows;
  `python -m pytest tests/test_validator_module.py tests/test_scene_tools_json.py -q`
  -> exit 0, 62 passed at `76f3ada` (the merged tip this run was made on);
  `tests/test_scene_tools_json.py::TestSceneReviewCustomValidators::test_registered_validator_reaches_the_tool_answer`,
  `src/maya_mcp_server/validator_module.py::scene_review_with_validators`.

- **Migration shape gate** — `check_migration_shape.py <base> <tip>` reads, per
  Python file modified between the merge base of the two revisions and the tip, the
  AST with every docstring *removed* and the count of docstring/comment blocks whose
  delimiters are unmatched or mis-nested (a stack, so `([)]` is a finding). The
  delimiter rule blocks; a differing AST prints `::warning:: CODE MOVED` and does
  not, because moving code is what most PRs exist to do — the version that made it
  an error is pinned to fail by the same test that expects the warning to pass.
  It exists because the entire existing gate set — ruff budget, monolith, TDQS,
  `llms.txt`, version consistency, gate-registry, mypy, `pre-commit`, the maya
  stub layer — stayed green on #90's commit that deleted a `(D-number: ` prefix
  from a docstring's first line and stranded its `)` on the second: the broken
  line is never edited, so no per-line scan can find it. Only an *increase* in bad
  blocks is a finding, because "balanced blocks must not fall" would fire on every
  migration; string literals stay in the AST comparison, because an injected-module
  template is payload, not prose. Runs in the `lint` job on pull_request and push;
  an event with no base prints `skipped` and a range whose Python files are all new
  prints `nothing to compare`, and neither is a verdict.
  Evidence: `tests/test_check_migration_shape.py::test_misnesting_is_invisible_to_aggregate_counts`,
  `tests/test_check_migration_shape.py::test_an_ordinary_code_change_does_not_block`
  (the file collects 32 tests, and the second pin there builds its own throwaway
  repo because the `test` job's checkout is not `fetch-depth: 0`, where a
  history-backed pin would skip. A prose block is a docstring or a run of
  consecutive standalone comment lines — a trailing comment ends the run and line 1
  never continues one — so a parenthetical that wraps is not read as two bad blocks
  while two unrelated fragments cannot cancel out a real stray delimiter. Paths come
  back NUL-delimited (`git diff -z`): plain `--name-only` quotes any non-ASCII name,
  and splitting on whitespace dropped that file from the range — a silent pass, which
  is the failure this ticket was raised to close. Blobs decode with the source's own
  encoding (`tokenize.detect_encoding`): under strict UTF-8 a UTF-8 BOM survived
  decoding only to make `ast.parse` raise on U+FEFF, reported as UNPARSEABLE, and a
  PEP 263 coding cookie raised UnicodeDecodeError straight out of `main`; a file that
  cannot be read or decoded is now a named finding and the rest of the range is still
  read. Nineteen mutants were run during review and each killed at least one test
  then — stack back to aggregate counts, CODE MOVED back to an error, prose skipped
  when code moves, blobs read from the base instead of the merge base, metric
  direction reversed, `--diff-filter=M` dropped, comment grouping disabled, one-line
  docstrings skipped again, unparseable side ignored, the line-1 sentinel removed, a
  trailing comment joining the run, the standalone gate dropped from the merge test,
  string literals taken as prose, paths split on whitespace, `-z` dropped from the
  listing, blobs decoded as strict UTF-8, a decode failure left to escape, an
  unreadable file found but not printed, and an unreadable file not affecting the
  exit code; the two registry-pinned tests above kill the first two, one each, and
  the last six are killed by throwaway repos on disk — a non-ASCII filename, a BOM, a
  cookie naming a codec that does not exist, and bytes that disagree with the cookie
  their own file declares.) The battery is a development harness, not a
  committed artifact, so that list is a point-in-time record: what the tree checks is
  the behaviour each mutant names, not the count of mutants.)

### Changed

- **Documented claims are checked against the tree** —
  `.github/scripts/check_doc_claims.py` reads the `[Unreleased]` lane plus the
  two rule files and fails a bullet that carries no allowed evidence form, a
  pointer that no longer resolves, a bare `path:line` cited anywhere in the
  bullet, or a test count that no longer matches the suite it cites. Run against
  the `[Unreleased]` lane as merged in #96 it reports 3 findings; against the
  lane as it stood before that repair (`def69db`) 14 findings across 9 bullets,
  including the three that described gates the governance teardown had already
  deleted. Reproduce either number by pointing this script at that revision's
  changelog. Four `[Unreleased]` bullets were then carrying only "run this
  command, here is what it printed" — which resolves to nothing after the fact,
  and whose weakest instance is a `git grep` whose only match is the line
  citing it. They now cite a pytest node, a registry key, or a commit-anchored
  `sha:path:line` (the pre-commit hook at `91ef7d5`, the CI step at `819e929`),
  so the standard stayed as written instead of widening to cover the drift.
  Released sections are never re-checked: they are
  point-in-time records, and a gate that "corrected" them would be a rewriting
  machine.
  Evidence: `tests/test_check_doc_claims.py::test_a_stale_count_claim_fails_the_gate`;
  `tests/test_check_doc_claims.py` (25 tests);
  `python .github/scripts/check_doc_claims.py` → doc-claims OK.

- **Sample-size floor counts verdict-bearing labels only (D-203)** —
  `MIN_ADJUDICABLE` in the polarity corpus probe measured `len(LABELLED_CORPUS)`,
  so `known_limitation` samples — which record a clause-scope trade the design
  made on purpose and can never move a verdict — counted toward the floor that
  gates a verdict. The floor now counts `true_negative + forgiven` only, and each
  guarded element independently needs ≥ 3 true negatives, so one element
  carrying the whole corpus cannot pass. The corpus gained 5 track-3 promotions
  (3 TN, 2 F) covering the `cannot`/`without` cue prefixes and the mirror-image
  clause position. Measured: 14 samples, adjudicable 12 == the floor,
  per-element TN 7 ≥ 3, 0 disagreements with the hand labels.
  Evidence: `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_per_element_counting_unit_is_the_sample_not_the_element_pair`,
  `tests/test_polarity_corpus_probe.py` (15 collected).

- **Line endings land in pre-commit, not CI (D-205 ③)** — `mixed-line-ending`
  with `--fix=lf` added to `.pre-commit-config.yaml`. The justification is measured,
  not asserted: before this hook landed, on this Windows host, 29 tracked files
  carried CRLF in the worktree while 0 of those carried CRLF in their HEAD blob.
  So `.gitattributes` already normalises at commit, and a CI line-ending scan
  would be a permanently green dead check. The pre-commit layer is where worktree
  bytes actually get fixed — and having now fixed them, the same scan returns 0
  for this worktree. Evidence: `91ef7d5:.pre-commit-config.yaml:18` — the hook as
  landed, cited at the commit that added it, so the line it names cannot drift.

- **TDQS disclosure ratchet CI gate (D-175)** — static AST and JSON
  validation script `.github/scripts/check_tdqs_disclosure.py` hard-gated in
  the CI lint workflow's `tdqs disclosure elements gate` step
  (`.github/workflows/ci.yml`), enforcing the required
  disclosure elements across the gated tool set against single-source
  specification `.github/tdqs-elements.yaml`.
  Evidence: `819e929:.github/workflows/ci.yml:51` — the step as wired when the
  gate landed; `tests/test_check_tdqs_disclosure.py` (44 passed).

- **TDQS polarity mechanism hardened to clause scope (D-190)** — the
  mutation-class existence guard in
  `.github/scripts/check_tdqs_disclosure.py::_negated` scopes the negation
  window to the enclosing clause instead of a fixed 80-char window, and
  `.github/tdqs-elements.yaml` gains the element-level `positive_exemptions`
  field plus the polarity direction limit (the guard applies only to purely
  positive pattern sets; negation-form elements stay unguarded). Negated-only
  matches stay warn-level. The two-track corpus measurement D-191①c requires is
  now a committed instrument instead of a per-round scratch probe:
  `.github/scripts/polarity_corpus_probe.py` (manual, not wired into CI).
  Evidence — environment: Python 3.11.9 on Windows;
  `python -m pytest tests/test_check_tdqs_disclosure.py -q` -> exit 0,
  17 passed, artifact in-repo
  (`tests/test_check_tdqs_disclosure.py::test_polarity_cross_clause_cue_does_not_negate`,
  `tests/test_check_tdqs_disclosure.py::test_polarity_same_clause_exemption_forgives_cue`,
  `tests/test_check_tdqs_disclosure.py::test_live_corpus_has_no_polarity_warnings`);
  `python .github/scripts/check_tdqs_disclosure.py` -> exit 0, 39 elements
  across 13 tools, artifact `.github/scripts/check_tdqs_disclosure.py`.

- **TDQS exemptions ripen at the 0.7.0 deadline** — all 12 grandfathered
  `coverage_exemptions` carry `due: 0.7.0`, so this release reaches their
  deadline. Per the D-204 2 tiering they emit warnings, not errors: the
  release that lands ON the deadline stays green, and the next version bump
  turns them into errors. Paying the debt — covering the tools or filing a
  D-168 renewal — is therefore the first thing 0.7.1 owes.
  Evidence: `.github/tdqs-elements.yaml::coverage_exemptions` (the 12 entries),
  `tests/test_check_tdqs_disclosure.py::test_due_warns_but_does_not_bite_on_the_deadline_itself`
  (the tiering itself).

### Removed

- **Governance layer teardown** — `docs/decision-ledger.md` and
  `docs/handoffs/` were retired in `1c5befe`; `docs/adr/`, `CONTEXT.md`, six
  CI gate scripts (`check_changelog_fixed.py`, `check_count_claims.py`,
  `check_error_codes.py`, `check_evidence_anchors.py`,
  `check_readme_skeleton.py`, `check_tool_count_claims.py`) and their four
  test files were removed in `716ba79`. Tracker moved to GitHub Issues;
  load-bearing decisions moved to comments at the code they constrain.

### Fixed

- **Counterfactual pins did not follow the pin-form canon they were written
  under (D-213 ②)** — the five S1/S2 counterfactual pins landed in
  the R46 lane under descriptive names (`test_a_helper_function_is_not_accepted_as_a_pin`
  and siblings) with no `counterfactual` docstring marker, so the clause that
  says a pin must be named `test_*_fails_the_gate` and declare itself a
  counterfactual was satisfied by prose in the module header rather than by the
  pins themselves. Same failure class as the phantom-pointer and false-count
  findings of this round: the rule existed, nothing checked the new code against
  it. Renamed to the canon form and gave each an explicit counterfactual
  docstring; the live-green control keeps its descriptive name because it is a
  positive control, not a counterfactual.
  Broken version: through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: `tests/test_check_gate_registry.py::test_a_helper_function_named_as_a_pin_fails_the_gate`,
  `tests/test_check_gate_registry.py::test_a_module_constant_named_as_a_pin_fails_the_gate`,
  `tests/test_check_gate_registry.py::test_a_non_test_class_method_named_as_a_pin_fails_the_gate`,
  `tests/test_check_gate_registry.py::test_a_class_not_named_test_prefix_fails_the_gate`,
  `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_an_unreviewed_track_3_promotion_fails_the_gate`;
  `python .github/scripts/check_gate_registry.py` → registry OK (the renames
  touch no registered pin node id).

- **The S2 review record pointed at a bare `path:line` for its central claim** —
  the correction notice cites where the promotion record lives using
  lines 206 to 215 of that script — a bare `path:line` that drifts on every
  edit. It also
  cited a line range that the same record's own derivation pin makes redundant.
  Now `path::symbol`.
  Broken version: through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: the correction notice in
  `docs/evidence/polarity-corpus-s2-post-hoc-review-2026-10-03.md` now cites
  `.github/scripts/polarity_corpus_probe.py::adjudicate`.

- **The polarity sample floor was counting each sample once per guarded element
  (D-221 ② / S4)** — the label tally sat inside the per-element loop, so the
  floor numerator came out multiplied by the number of guarded elements. With
  one guarded element the arithmetic coincides with the correct reading, which
  is exactly why the live-green test could not see it.
  Broken version: through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_per_element_counting_unit_is_the_sample_not_the_element_pair`;
  `python .github/scripts/polarity_corpus_probe.py` → `samples=14`,
  `adjudicable (true_negative + forgiven) = 12`, per D-203's arithmetic.

- **`scene_review` was described as having 11 "dimensions" in two places** —
  the 11 are checks; the aesthetic dimensions are 5
  (`color_theory`, `spatial_composition`, `proportion_scale`,
  `lighting_quality`, `visual_flow`). A reader following the old wording would
  have looked for an 11-dimension breakdown that does not exist. Both strings
  were agent-facing; the count-claims gate that had read docs rather than
  source was removed in the same teardown, so this entry records the fix.
  Broken version: through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: the five keys assigned in
  `src/maya_mcp_server/maya_scene_module.py::_compute_full_aesthetic_score`;
  `python .github/scripts/check_tdqs_disclosure.py` → exit 0 over the
  agent-facing description surface.

- **The track-2 floor report omitted D-198 ⑤'s second precondition
  (D-221 ② / S3)** — hard admission to the TDQS gate needs the floor AND the
  primary track's zero-false-rejection verdict, but printing only the floor
  verdict let "floor met" read as the whole promotion decision.
  Broken version: through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_s3_two_precondition_caveat_is_printed`.

- **An overdue TDQS exemption could not fail CI (D-204)** — the `due` field was
  compared with `current >= due` and always warned, so a waiver left past its
  deadline for a release stayed open-ended for free: the check could not fail,
  which is the blind spot D-195 4 exists to close. Now `== due` warns (the
  release landing ON the deadline stays green) and `> due` errors, naming the
  five D-168 renewal elements. All 12 live exemptions are due 0.7.0 against
  version 0.5.0, so the 0.6.0 release stays green.
  Broken version: from D-195 4 through 0.5.0 (unreleased lane, never shipped); fixed version: 0.7.0.
  Evidence: `tests/test_check_tdqs_disclosure.py::test_past_the_deadline_is_an_error_not_a_warning`,
  `tests/test_check_tdqs_disclosure.py::test_due_warns_but_does_not_bite_on_the_deadline_itself`,
  `python .github/scripts/check_tdqs_disclosure.py` → exit 0.

- **TDQS warnings were counted and annotated wrongly (D-204)** — the gate's
  summary line labelled the whole warning list "polarity warnings", so the
  first time the tree reached a release deadline it described 12 ripe
  exemptions as polarity findings; it now reports the total and each class it
  can name. Coverage findings also printed as `::warning::::warning file=…`
  because their builders carry the prefix `main` added again, and element-scan
  findings as `::warning::file=…` where the path is message text; neither
  class carried file attribution, and both now reach GitHub with `file=` in
  the command header. The two live controls that had encoded the
  stricter reading were aligned with the tiering: the corpus control no longer
  asserts an empty warning list — the deadline fills it — and now checks the
  warning tally against the register, and the overdue control still fails on
  an EXPIRED exemption. The three deadline-boundary tests now run against a
  one-entry fixture instead of the live register, so covering or renewing an
  exemption does not change what they assert.
  Broken version: 0.6.0 (latent — no exemption was ripe, so the mislabel never
  printed, and the gate script is in neither the wheel nor the sdist); fixed version: 0.7.0.
  Evidence: `tests/test_check_tdqs_disclosure.py::test_main_prefixes_once_and_names_every_warning_class`,
  `tests/test_check_tdqs_disclosure.py::test_live_corpus_has_no_polarity_warnings`,
  `tests/test_check_tdqs_disclosure.py::test_live_no_exemption_is_overdue`,
  `tests/test_check_tdqs_disclosure.py::test_due_warns_but_does_not_bite_on_the_deadline_itself`.

## [0.6.0] - 2026-10-05

Release-bearing floor update. Tag 语义基点历史锚：`f97857f`（exec-A: R44 description floor, #67）。本版本依据 D-224 改锚至 HEAD bump commit 发布，包含描述地板重写、严格策略模式及用户面发现治理；R46 纯 CI 治理件保留在 [Unreleased]。

### Added

- **Strict policy mode (D-207 ①⑦)** — three operator flags
  (`MAYA_MCP_DISABLE_EXECUTE`, `MAYA_MCP_DISABLE_WRITE_MODULE`,
  `MAYA_MCP_DISABLE_ARBITRARY`) remove escape-hatch tools from `tools/list` and
  deny the call with `[policy_disabled]`, audited as `rejected`. One choke
  point in the pipeline, none in the tool bodies; read-only tools unaffected.
  Evidence: `tests/test_pipeline.py::TestStrictPolicyMode` (19 collected: 5 functions,
  parametrised), plus `.github/scripts/liveness_probe.py` — a committed probe that
  spawns the real server over stdio and observes 25 tools by default and 22 under
  `MAYA_MCP_DISABLE_ARBITRARY=1`, with 0 escapes leaked and the read-class surface
  retained. It reads its expectation from `POLICY_ENV_FLAGS`, so it cannot assert
  a stale set.
  `src/maya_mcp_server/pipeline.py::policy_disabled_tools`,
  `src/maya_mcp_server/security.py::PolicyDisabledError`.

- **`llms.txt` discovery file + generator gate (D-207 ②)** — 75 lines, under
  the 100-line cap, DERIVED from `pipeline.TOOL_ANNOTATIONS` and each tool’s own
  docstring. Hand-editing it fails the lint job.
  Evidence: `tests/test_check_d207_gates.py::TestLlmsTxtChecker` (12 collected),
  `python .github/scripts/check_llms_txt.py` → `llms.txt OK: 75 lines, 25 tools`.

- **Error-code reference page + code-set gate (D-207 ④)** —
  `docs/guide/error-codes.md` is derived from `security.py`; the gate fails on
  drift in EITHER direction (a code with no row, a row with no code). The
  precondition was verified first: the D-019 `[code]` prefix contract already
  existed, so the page is not a standalone promise.
  Evidence: `tests/test_check_d207_gates.py::TestErrorCodesChecker` (8 collected),
  `python .github/scripts/check_error_codes.py` → `10 codes, doc set == code set`.

- **Session-lifecycle matrix (D-207 ③)** — `docs/guide/session-lifecycle.md`,
  one page, four columns (exit path × teardown trigger × residual state ×
  worst-case residual window), marked as a summary view subordinate to the ADR.
  Evidence: its nine anchor references — eight `path::symbol` plus one ADR file
  path — each verified to resolve, with the composition itself machine-checked by
  `tests/test_check_d207_gates.py::TestErrorCodesChecker::test_session_lifecycle_anchor_composition_is_what_the_changelog_claims`;
  `tests/test_session_manager.py::TestCodedSessionErrors::test_no_sessions_raises_coded`,
  `tests/test_module_teardown.py::TestCreateModuleTeardown::test_teardown_called_and_resources_closed`.

### Changed

- **TDQS description quality specification (D-174)** —
  machine-readable specification `.github/tdqs-elements.yaml:1` establishing P0
  required disclosure elements and single-direction `Boundary:` conventions.

- **P0 core tool descriptions rewritten (D-172)** —
  `execute_code` (`src/maya_mcp_server/server.py:345`) rewritten to disclose
  arbitrary code scope, full session privileges, irreversible execution,
  `result_type` envelope, and session prerequisites; `write_module`
  (`src/maya_mcp_server/server.py:292`) rewritten to disclose session
  prerequisites, in-memory overwrite semantics, and `execute_code` boundary;
  `scene_validate` (`src/maya_mcp_server/scene_tools.py:473`) rewritten to
  disclose read-only spatial constraints without `auto_fix` mutations, session
  prerequisites, and disambiguation boundaries.

- **P1 scene analysis tool disambiguation boundaries (D-173)** —
  added single-direction `Boundary:` lines across 9 scene tools in
  `src/maya_mcp_server/scene_tools.py:147` and
  `src/maya_mcp_server/introspect_tools.py:35` to eliminate conceptual
  overlap across spatial inspection and auditing tools.

- **Tool instructions and threat model alignment (D-173④)** — synchronized
  FastMCP server instructions (`src/maya_mcp_server/server.py:67`) and
  security threat model (`docs/threat-model.md:162`) to reflect `execute_code`
  arbitrary execution privilege and `scene_validate` read-only constraint semantics.

- **Description floor rewrite — `scene_measure` measurement contract (R44, D-195/D-196)** —
  the scene-measurement descriptions were rewritten to the disclosure floor
  (explicit units, frame/session prerequisites, read-only boundary), landing as
  the release-bearing `exec-A` batch `f97857f` recorded as the tag semantic
  basepoint above.
  Evidence: `f97857f:src/maya_mcp_server/scene_tools.py:376`,
  `tests/test_scene_tools.py::TestCosFormatterIntegration::test_format_measure_cos_roundtrip`.

### Fixed

- **`check_error_codes.py` crashed on a doc path outside the repo** — the gate
  called `Path.relative_to(REPO)` unguarded, so a test pointing it at a tmp
  path raised `ValueError` instead of reporting drift. Caught by
  `tests/test_check_d207_gates.py::TestErrorCodesChecker::test_undocumented_code_is_reported`
  and fixed
  in the checker rather than by widening the test.
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.
  `.github/scripts/check_error_codes.py::_rel`.

- **`llms.txt` linked to a repository this project has never occupied** — the
  generator hardcoded an owner name, and because the gate compared the generated
  file against its own constants the wrong links reported green indefinitely. That
  was a fabricated identifier, not a typo. Every URL now derives from
  `[project.urls] Repository` in `pyproject.toml`, so a fork or a rename moves
  the links with the project.
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.
  Evidence: `tests/test_check_d207_gates.py::TestLlmsTxtChecker::test_doc_urls_are_derived_from_pyproject_not_hardcoded`,
  `.github/scripts/check_llms_txt.py::repo_url`.

- **A tool with no section heading vanished from `llms.txt` silently** — the
  coverage check lived inside the byte-equality branch, so in the one case that
  matters (a tool added to the registry and to no heading, where the renderer
  drops it and therefore produces no diff) it could not fire. Coverage is now
  asserted independently of the comparison, and an incomplete section map is
  itself an error.
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.
  Evidence: `tests/test_check_d207_gates.py::TestLlmsTxtChecker::test_a_tool_absent_from_the_page_is_reported`.

- **MCP ImageContent snake_case attribute alignment** — align `mt.ImageContent`
  instantiation to use standard snake_case `mime_type` instead of deprecated
  `mimeType` (`src/maya_mcp_server/visual_tools.py:145`), resolving mypy
  `call-arg` violation and `FastMCPDeprecationWarning` during viewport
  snapshot processing with MCP SDK v2 (`tests/test_visual_tools.py:245`,
  `tests/test_visual_tools.py:259`).
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.

- **FastMCP 4.x / 2.14.x test harness compatibility** — adapt test suite for
  library upgrades: import `ToolResult` with fallback order from
  `fastmcp.tools.base` to `fastmcp.tools.tool` to `mcp.types.CallToolResult`
  (`tests/test_pipeline.py:17`), support both raw decorated functions in
  FastMCP 4.x and legacy `.fn` attributes via `getattr` in session and scene
  tool tests (`tests/test_qt_channel.py:636`,
  `tests/test_scene_tools_json.py:255`), and filter warnings ahead of imports
  in conftest (`tests/conftest.py:33`).
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.

- **The per-element sample floor could report a false green** — the thin-element
  list iterated the true-negative dict instead of the guarded elements, so an
  element with zero true negatives had no key, was skipped, and fell through to
  the branch announcing that every element cleared the floor. The floor verdict is
  now reported independently of the label-agreement verdict, so a disagreement
  can no longer swallow a floor violation.
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.
  Evidence: `tests/test_polarity_corpus_probe.py::TestD203FloorCaliber::test_element_with_zero_true_negatives_is_reported_not_passed`.

- **The overdue-exemption message misdescribed the D-168 ④ renewal requirements** —
  it listed five items of our own invention. The real five (D-168 ④ as revised by
  D-176) are a `gate_authority` countersignature distinct from the `debt_owner`, an
  event-anchored rather than calendar expiry, the per-row renewal cap of 2, a
  re-validated reason, and the waiver lane closing after gate review.
  Broken version: unreleased (introduced and fixed within the 0.6.0 development cycle, never shipped); fixed version: 0.6.0.
  Evidence: `tests/test_check_tdqs_disclosure.py::test_past_the_deadline_is_an_error_not_a_warning`.

## [0.5.0] - 2026-09-30

Verification-milestone release — **no runtime code changes since 0.4.1**.
The delta is evidence and governance: the real-Maya verification window
executed and its results are now in-repo, machine-readable form.

### Added

- **Real-Maya verification evidence pack** — the ten-frame live window ran
  on Maya 2024 (Windows, en_US, published artifact `uvx mcp-for-maya@0.4.1`)
  and landed as `docs/evidence/real-maya-window-2026-09-30.md` plus 20
  probe artifacts under `docs/evidence/probes/` (D-153 three-layer closeout).

- **Linux server-side verification** — the published artifact installs and
  serves over stdio on Linux (WSL2/Kali, Python 3.13), and the Qt-channel
  socket test suite passes 42/42 including RST/FIN semantics
  (`probe-box06-linux-wsl.json`). Residual: the in-Maya channel under a
  Linux-hosted Maya remains unverified (no Linux install on host).

- **Machine-checkable v1.0.0 gate waiver list** —
  `docs/evidence/gate-waiver-list-1.0.0.json` records the three-state gate
  (Pass / Waived with owner+expiry+reason, fail-closed / Blocked=empty)
  adopted in D-163.

- **MCP Registry listing** — `io.github.Xxx91n/mcp-for-maya` v0.4.1 is
  active on the official registry (published 2026-09-30).

### Known limitations (unchanged disclosure discipline)

- `scene_viewport_snapshot` fails deterministically on the test station
  (VP2 `capture_failed` — Issue #53; the playblast-based
  `scene_render_preview` is verified working).
- mayapy on the verification host is env-broken; Tier-2 suite deferred.
- Maya 2025/2026 and in-Maya Linux lanes are explicitly not-verified.
- Client-UI image rendering verified at protocol level only (Inspector
  --cli); Claude Code/Codex seats were blocked by client-side model/proxy
  configuration, not by this server.

## [0.4.1] - 2026-09-29

### Added

- **MCP Registry ownership marker (D-143)** — added
  `<!-- mcp-name: io.github.Xxx91n/mcp-for-maya -->` ownership marker to
  `README.md` and `README.zh-CN.md` to satisfy the official MCP Registry
  publishing authentication prerequisite for package name ownership.
  Evidence: `README.md:1` + `README.zh-CN.md:1`.

- **PyPI simple+JSON dual-source probe lane (D-142γ)** — added
  `.github/scripts/check_pypi_index.py` probe lane integrated into the
  weekly resolution-drift canary in `.github/workflows/ci.yml` (reading both
  PEP 691 JSON / HTML simple index and project JSON APIs) to catch CDN split
  and index desynchronization regressions before release verification.
  Evidence: `.github/scripts/check_pypi_index.py:1` +
  `tests/test_check_pypi_index.py::test_both_green_is_clean`.

- **Release-body disclosure appendix assertion script (D-142β)** — added
  `.github/scripts/check_release_appendix.py` to enforce preflight item 6
  weak assertions against GitHub Release notes, validating disclosure
  appendix existence and issue reference formatting. Evidence:
  `.github/scripts/check_release_appendix.py:1` +
  `tests/test_check_release_appendix.py::test_pass_when_appendix_present_and_issue_open`.

- **Distribution surfaces registry table (D-144, D-145)** — created
  `docs/distribution-surfaces.md` tracking listing-surface three-state
  registrations (actionable, passive-observation-with-trigger, structural-rejection)
  alongside 30-day post-publish verification obligations.
  Evidence: `dfbc572:docs/distribution-surfaces.md:1`.

### Changed

- **Release tag and baseline location hygiene governance (D-150②③)** —
  standardized forward release tagging to annotated tags (`git tag -a`) and
  bare `vX.Y.Z` release titles, while confirming `mypy-baseline.txt`
  legitimacy at repository root per upstream tooling defaults. Evidence:
  `docs/decision-ledger.md:160`.

- **Contributing guide PR tip budget policy clarification (D-142)** —
  clarified in `CONTRIBUTING.md` that budget gates evaluate PR tip state
  rather than mid-PR transients. Evidence: `CONTRIBUTING.md:36`.

## [0.4.0] - 2026-09-28

### Added

- **CI tool-count claims gate (D-121)** —
  `.github/scripts/check_tool_count_claims.py` runs in the lint job:
  `N tools total` / `all N tools` claims (plus the zh-CN mirror
  shapes) in live docs — README.md, README.zh-CN.md, AGENTS.md,
  docs/threat-model.md — and the latest CHANGELOG release section are
  asserted against the count derived statically from
  `pipeline.TOOL_ANNOTATIONS` (ast, no project deps). Historical
  release sections are exempt by construction — they record the
  artifact's count at its own release time. The stale landing-time
  count in the [0.3.0] `scene_export` bullet is corrected in the same
  commit; new bullets avoid absolute tool totals (relative wording
  only) so the gate stays quiet. Evidence:
  `.github/scripts/check_tool_count_claims.py:115` +
  `tests/test_check_tool_count_claims.py::test_repo_surface_currently_consistent`.

- **Drift-canary red -> issue artifact (D-123)** — the weekly
  resolution-drift job gains an independent trailing `drift-notify`
  job in `.github/workflows/ci.yml` driven by
  `.github/scripts/notify_drift_canary.py`: first red opens one
  dedup issue per workflow+branch, continued reds comment on it,
  recovery comments and auto-closes. Job-level `issues: write`
  escalation only (workflow stays read-only) and the job is
  `continue-on-error` so its own failure never masks the drift red.
  The v1.0.0 release checklist gains a hard item — at least
  one human canary-review record (result + attribution in the
  decision ledger, red or green) must exist before v1.0.0 ships
  (obligation registered as D-127). Evidence:
  `.github/workflows/ci.yml:120` (drift-notify job) +
  `.github/scripts/notify_drift_canary.py:109` +
  `tests/test_notify_drift_canary.py::test_red_creates_issue_when_none_open` /
  `::test_green_closes_open_issue`.

- **Monolith line-count ratchet (D-125)** —
  `src/maya_mcp_server/maya_scene_module.py` is capped by
  `.github/monolith-budget.json` (frozen at its landing-time count)
  enforced by `.github/scripts/check_monolith_budget.py` in the lint
  job: over budget fails, under budget warns "may be lowered" so the
  ratchet keeps closing instead of decaying into a high-water mark.
  Growth channel: human-approved budget edit in the same PR with the
  reason stated; new Maya-side capability routes to a
  separate file in the same injection unit
  (`introspect_module.py` is the first case). Evidence:
  `.github/monolith-budget.json:2` +
  `.github/scripts/check_monolith_budget.py:39` +
  `tests/test_check_monolith_budget.py::test_repo_monolith_within_budget`.

- **CI append-only guard for published assets (D-113, D-081)** —
  `.github/scripts/check_assets_append_only.py:68` runs in the lint job:
  pure additions under `.github/assets/` pass, while
  delete/modify/rename fail the job (`git diff --no-renames
--diff-filter=DMRT`; merge-base three-dot on pull_request,
  `before..after` on main pushes, all-zero `before` skips). Escape
  hatch: maintainer-aware merge with the removal stated in the PR body
  plus a ledger note. Tests: tests/test_check_assets_append_only.py.

### Changed

- **Install path migrated to uv.lock dual-track (D-112)** — `uv.lock`
  committed (113 packages); CI test/mypy and release-test jobs now run
  `uv sync --frozen` + `uv run` on the locked resolution, dev deps moved
  to PEP 735 `[dependency-groups]`; floating-resolution coverage moved
  to a weekly drift canary job (`uv lock --upgrade`, Mon 06:37 UTC).
  Dev setup: `uv sync --frozen` (pip >=25.1 can still
  `pip install -e . --group dev`). Evidence: uv.lock, pyproject.toml:38
  `[dependency-groups]`, .github/workflows/ci.yml:102 resolution-drift
  canary job.

- **fastmcp 4.x migration (D-105, D-099 trigger gates satisfied)** —
  dependency pin narrowed from `>=2.14,<3.0.0` to `>=4.0.0,<5.0.0`
  (dual anchors in pyproject.toml: corrected #18/#36 red history +
  upstream minor-may-break releases policy). Code deltas: MCP SDK v2
  snake_case field renames (`read_only_hint`/`mime_type`/`ToolResult`
  import path — the earlier camelCase-breakage attribution was
  root-cause-corrected by the R25 spike). Both AuthlibDeprecationWarning
  pytest exemptions removed — the registered trigger fired (auth
  providers moved to joserfc). `scene_describe` gains the D-110
  response budget (`limit` param, 200 soft / 1000 hard per face,
  `*_truncated` + totals disclosure). Evidence:
  pyproject.toml (fastmcp >=4.0.0,<5.0.0 pin),
  src/maya_mcp_server/introspect_module.py:82-83
  (`_DESCRIBE_SOFT_CAP`/`_DESCRIBE_HARD_CAP`),
  tests/test_introspect_tools.py, tests/test_introspect_module.py.

### Removed

- **Dormant aesthetic engine retired (D-124)** — deleted
  `src/maya_mcp_server/aesthetic_engine.py` (1,420 lines, zero
  production references across nine rounds) and its dedicated
  `tests/test_aesthetic_engine.py` (58 tests exercising only the
  dormant module) in the same commit. The Maya-side inline
  `_score_*` functions in `maya_scene_module.py` remain the sole,
  live implementation — the single-source goal once
  vetoed now achieved in the opposite direction; the ADR carries
  errata + status notes, not a reopen. Coverage note: any numeric
  coverage delta reflects deleting dormant-only tests; production
  coverage is unchanged (`tests/test_maya_scene_module.py` exercises
  `_score_*` through the stub). Baselines lowered with the reason
  stated: `.github/ruff-baseline.json` (src E741 14→8 / F841 5→4;
  tests E741 10→3 / F401 16→9 / N801 1→0), `mypy-baseline.txt`
  (38 stale entries removed, 237→199), `.pre-commit-config.yaml`
  exclude updated. Evidence: `docs/decision-ledger.md` D-038/D-124 rows
  - `tests/test_maya_scene_module.py::test_aesthetics_sampling`
    (production-path coverage). Recall path: `git log -G aesthetic_engine`.

## [0.3.0] - 2026-09-27

### Added

- **`scene_export` — FBX/OBJ/USD scene export (D-091/D-092)** — new
  per-domain injected module `_mcp_export`
  (`src/maya_mcp_server/export_module.py::export_scene`) + host tool
  (`src/maya_mcp_server/export_tools.py::register_export_tools`,
  registered in `src/maya_mcp_server/server.py`), 25 tools total.
  Contract: path normalized (expanduser+abspath), parent dirs
  auto-created, existing target rejected unless `overwrite=True`;
  format enum {fbx,obj,usd} with extension inference, missing-extension
  append, and conflict-is-an-error mirror rules (live-pinned type
  tokens `FBX export`/`OBJexport`/`USD Export`); `objects=None` ->
  exportAll, a list is `objExists`-prevalidated (no partial export) and
  drives exportSelected with the prior selection restored in a finally;
  `prompt=False`/`force=True` forced; scene modified flag untouched.
  Returns `{path, format, objects_exported, size_bytes, duration_ms,
warnings}` with a structured domain-error family
  (invalid_format/invalid_path/empty_objects/missing_objects/
  plugin_missing/export_failed). Alembic deliberately excluded —
  AbcExport is not a cmds.file surface.
  (`tests/test_export_module.py`, `tests/test_export_tools.py`,
  `tests/test_pipeline.py::TestToolAnnotations`,
  `docs/threat-model.md` §5 local-file-write row)

- **`scene_describe` / `scene_nodes` — scene-graph introspection
  (D-094/D-095)** — first consumer of the same-injection-unit
  assembly: the Maya side lives in a separate host-maintained
  file (`src/maya_mcp_server/introspect_module.py`) concatenated into
  the `_mcp_scene` injection payload by `scene_tools` /
  `client.ensure_module_injected(extra_source_paths=...)` — one module
  name, one trigger, one failure domain; no `_mcp_introspect` module
  exists. Host tool layer: `src/maya_mcp_server/introspect_tools.py`,
  25 tools total. `scene_describe(node, attrs=None,
include_values=False, include_connections=True)` returns per-attribute
  metadata (attr_type/readable/writable/connectable/keyable/multi/
  hidden/locked/storable/children/index_matters/enum/listEnum/min/max,
  values+soft ranges behind include_values) plus directional plug-level
  connections {src_plug, dst_plug, direction}; domain errors
  node_not_found/attr_not_found (named-attr aborts the whole call, no
  partial metadata) /query_failed. `scene_nodes(type=None, pattern=None,
dag_only=False, inherited=True, limit=50, cursor=None,
include_type_counts=False)` enumerates DAG + dependency nodes with
  honest pagination (total_count/has_more/next_cursor, hard cap 100,
  invalid_cursor on stale tokens). Boundaries are explicit:
  scene_describe is API-level self-description (spatial stays with
  scene_inspect); scene_nodes is graph inventory (overview stays with
  scene_snapshot). Evidence: tests/test_introspect_module.py,
  tests/test_introspect_tools.py (dual-channel injection covered),
  docs/visual-callform-matrix.md “Introspection call sites”.

### Changed

- **Ruff pin bump 0.15.20 -> 0.16.7 (D-089)** — the two pinned sites
  moved together: `.pre-commit-config.yaml` rev and
  `.github/workflows/ci.yml` `uvx ruff@` pin; dependabot.yml now ignores
  fastmcp semver-major (PR #18 CI red: ToolAnnotations kwargs
  camelCase->snake_case is an API migration, not a pin bump).
- **`_delete_if_exists` primitive (D-090)** — the three
  `objExists->delete` call sites in `asset_module.py` (stale-DG batch
  loop + bump2d/displacement half-wire rollbacks) converge on one
  zero-condition helper; rollback block bodies unchanged
  (`src/maya_mcp_server/asset_module.py::_delete_if_exists`,
  regression net `tests/test_asset_module.py` incl. `TestBumpOrphan`).

- **Host-side injected-module calls unified (`module_call` /
  `exec_module_code`, D-098)** — four verbatim-isomorphic
  `_X_call`/`_exec_X` copies (scene/asset/export/visual) generalized
  into domain-agnostic call-construction primitives in
  `src/maya_mcp_server/client.py`; the P0-2 "user input never becomes
  executable source text" contract moved with `module_call`.
  `scene_tools._execute_scene_code` keeps the cache branch over the
  shared no-cache core — its cached value is now the already-decoded
  object (the same dict/list is returned on every cache hit instead of
  a fresh decode of a cached string; call sites only read it, and a
  decode failure no longer enters the cache). Per-domain
  `_ensure_X_injected` binders unchanged. Evidence:
  tests/test_client.py::TestModuleCall.

- **Debt accounting — T-06 / T-07 (registered debts,
  not shipped)** — T-06 (aesthetic-engine single-sourcing:
  `aesthetic_engine.py` stays dormant, the Maya-side inline
  `_score_*` functions remain the live implementation; consolidation
  decision per D-038, trigger = T-06 scheduling) and T-07
  (`maya_scene_module` monolith split — the D-095 introspection unit
  above is its first migrated slice; further slices follow the
  injection-module admission criteria). Ledger: `docs/decision-ledger.md`.

### Fixed

- **bump2d orphan cleanup symmetry (D-083)** — a `setAttr`/`connectAttr`
  failure mid-wiring in `_wire_map`’s `normal`/`normal_dx` branch left a
  half-created `bump2d` node orphaned in the scene; it is now deleted on
  every failure path, matching the `displacement` branch’s D-082b
  contract (`src/maya_mcp_server/asset_module.py::_wire_map`,
  `tests/test_asset_module.py::TestBumpOrphan` — both connect paths, the
  `bumpInterp` setAttr path, and the no-`normalCamera` early return).

## [0.2.1] - 2026-09-24

### Fixed

- **Poly Haven single-asset texture wiring** — `split_texture_key()`
  only recognised compound `<part>_<suffix>` keys, so single-piece
  assets (e.g. `vintage_pocket_watch`, `metal_tool_chest`) silently
  downloaded zero textures and imported as untextured shells. Bare
  keys (`Diffuse`, `nor_gl`, `Metal`, `Rough`, `AO`, `ARM`, ...) now
  map to the asset's single unnamed part; compound matching is
  case-insensitive (`Body_Diff` no longer drops). Regression tests
  cover the bare-key and case-variant forms in `select_files()`
  (`tests/test_polyhaven.py::TestSelectFiles`).
- **Temp-file injection hygiene (D-082a)** — the native-channel
  fallback in `asset_tools.py::_ensure_asset_injected` and
  `scene_tools.py::_ensure_module_injected` staged module source at a
  predictable shared temp path with default perms and no cleanup; it
  now uses `mkstemp` under `platformdirs.user_cache_dir("mcp-for-maya")
/inject`, chmod `0600`, try/finally unlink on success and failure
  (`tests/test_scene_tools.py::TestInjectionHygiene`,
  `tests/test_asset_tools.py::TestInjectionHygiene`,
  `tests/test_qt_channel.py::test_native_client_keeps_tempfile_fallback`).
- **Displacement wiring cleanup (D-082b)** — a `connectAttr` failure
  mid-wiring left a half-created `displacementShader` node orphaned in
  the scene; `_wire_map` now deletes it on every failure path
  (`src/maya_mcp_server/asset_module.py::_wire_map`,
  `tests/test_asset_module.py::TestDisplacement` — positive +
  negative + orphan-cleanup cases). Note: the R3 audit's "connection
  impossible" claim was refuted by a live Maya 2024 probe
  (`disp.displacement -> sg.displacementShader` connects —
  `docs/evidence/probes/probe-displacement.json`); "connected" is still not
  "renders correctly" — visual proof stays on the gui/human_verify tier.
- **Poly Haven surface hardening (D-082f)** — bare `int()` on
  API/HTTP-controlled fields could escape the `AssetError` domain as a
  raw `ValueError`; now `_as_int` maps them to `bad_response`
  (`src/maya_mcp_server/polyhaven.py`). The multi-MB `/assets` index
  carries a 300 s TTL cache (`SEARCH_INDEX_TTL_S`) so repeated
  `asset_search` calls don't re-pull the listing — unrelated to the
  download path's fresh-metadata revalidation rule. The supplementary
  `asset_import` audit row now records real download+import wall time
  instead of the `duration_ms: 0.0` placeholder
  (`src/maya_mcp_server/asset_tools.py::_audit_asset_download`,
  `tests/test_polyhaven.py::test_index_ttl_cache_bounds_calls`,
  `test_dirty_content_length_is_domain_error`,
  `test_dirty_size_in_payload_is_domain_error`,
  `tests/test_asset_tools.py::test_audit_duration_ms_is_measured`).
- **VP2 readback direction probed at runtime (D-082d)** —
  `_VP2_READBACK_BOTTOM_UP` was a compile-time constant arbitrating a
  runtime variable (cross-GPU differences were a known blind spot);
  `visual_module._vp2_direction` now resolves it per-session on first
  capture via an asymmetric pure-color probe — disposable ortho camera
  - red `surfaceShader` cube, net-zero (undo recording suspended
    without flushing, selection / panel camera / scene-dirty flag
    restored, every node deleted on every path). The constant is demoted
    to fallback default; `MAYA_MCP_VP2_BOTTOM_UP=0|1` is the documented
    override (`src/maya_mcp_server/visual_module.py::_probe_vp2_direction`,
    `tests/test_visual_tools.py::TestVp2DirectionProbe`).
- **0.2.0 changelog wording correction (D-082c)** — the cache
  mechanism was described as "manifest-based"; the actual mechanism is
  fresh-metadata revalidation + per-file size/md5 re-verification
  (`src/maya_mcp_server/polyhaven.py::_verify_local`), with
  `manifest.json` a write-only audit artifact.

### Changed

- **Camera default names use the `CAM_` prefix (D-082f)** —
  `create_camera_shot`/`create_orbit_camera` and their `camera_create`/
  `camera_orbit` tool wrappers default to `CAM_shot`/`CAM_orbit`
  instead of `shot_cam`/`orbit_cam`, matching the project's own naming
  audit (`maya_scene_module.py::_MAYA_STANDARDS`,
  `src/maya_mcp_server/scene_tools.py:649`). Externally visible:
  unnamed camera calls now produce `CAM_*` nodes.
- **Generated materials are `standardSurface` (D-082e)** —
  `_new_material` emits Maya's PBR default instead of `blinn`; the
  texture wiring table is attribute-aware: color -> `color|baseColor`,
  roughness -> `specularRoughness|roughness`, metalness ->
  `metalness|metallic` (the old `reflectivity` fallback is dropped —
  specular strength is not metalness), normal -> `normalCamera`,
  AO -> `base|diffuse` (`src/maya_mcp_server/asset_module.py`,
  `tests/test_asset_module.py::TestStandardSurface`). The stub material
  attribute model was re-pinned to live-probe evidence: blinn carries
  `reflectivity`/`specularRollOff` but no `specularRoughness`;
  standardSurface has no `color`/`diffuse`/`ambientColor` and gains
  `base` (`tests/maya_stub/scene.py`).
- **README facade rework (T-20, D-078~D-081)** — design banner restored
  at top (`hero.svg` embeds a real `scene_viewport_snapshot` HUD capture
  in its viewport slot); all demo imagery consolidated into one
  `Prompt | Result` showcase table (involute watch movement, low-poly
  L-system bonsai, Poly Haven workbench, low-poly street block,
  Utah teapot recreation, `scene_review` before/after pair at 53.7→64.2)
  plus a full-width 20-frame orbit GIF; every image reference is an
  absolute `raw.githubusercontent.com` URL on `main` so assets render
  on PyPI (a living-branch reference by design — `.github/assets/` is
  append-only so historical release pages keep rendering); generation
  scripts checked in under
  `.github/assets-src/t20/`; `README.zh-CN.md` mirrored (anchor
  `f8e6869`). Retired: `hero.png`, `row1-4`, `shot-hero`, `shot-alt`.

## [0.2.0] - 2026-09-23

### Added

- **Poly Haven asset library (T-19a, D-074/D-075)** — two new tools
  bringing the count to 22:
  - `asset_search` — host-side Poly Haven index query
    (`api.polyhaven.com/assets`); read-only, needs no Maya session.
  - `asset_import` — downloads the model (FBX + textures) via
    HTTPS into a platformdirs cache, then imports into Maya.
  - Host-side guardrails in `polyhaven.py`: HTTPS + host whitelist
    (`api.polyhaven.com`, `dl.polyhaven.org`, `dl.polyhaven.com`),
    mandatory User-Agent, timeout, per-file 256 MiB / per-call 512 MiB
    caps, official per-file md5 verification + sha256 audit records,
    cache reuse gated on fresh /files metadata revalidation plus
    per-file size and md5 re-verification (`manifest.json` is a
    write-only audit artifact, never a cache-validity source —
    no silent stale-cache serving; offline yields the structured
    `network_unavailable` error).
  - Maya-side `_mcp_asset` (lazy-injected, zero network by design):
    fbxmaya plug-in gate, `FBXImportConvertUnitString=m` unit lock,
    `GRP_asset_<asset_id>` grouping with same-name dedup (repeat
    imports report the existing group; `force=True` opts out),
    default 100k-face polycount gate (`allow_high_polycount`
    override, audited), post-import dims sanity warnings, texture
    auto-wiring by filename suffix (`diff/rough/metal/nor_gl/ao/disp/
arm`) with sRGB/Raw color spaces and bump2d normal maps.
  - Both tools carry audit rows incl. download URL/size/hash detail,
    and are the first tools annotated `openWorldHint=True`
    (threat-model §4/§5 updated accordingly).
- **README restructure (T-19b, D-072)** — `README.md` is now the
  English source-of-truth; the Chinese text moved to
  `README.zh-CN.md` (convenience mirror carrying a `synced-with`
  commit anchor); `README_en.md` deleted. Language selectors sit
  above all content, and CI now runs a heading-skeleton parity check
  (.github/scripts/check_readme_skeleton.py) in the lint job.

### Fixed

- Stub/`maya.cmds` surface extended for the asset path
  (`maya.mel.eval`, `pluginInfo`, `loadPlugin`, `shadingNode`,
  `createNode`, `setAttr`, `connectAttr`, `disconnectAttr`,
  `polyEvaluate`, `exactWorldBoundingBox`, `sets` create/edit,
  `objectType isAType=dagNode`, FBX-import fixture via `cmds.file`)
  — all verified present on real Maya 2024 and recorded in
  `presence-baseline.json`.
- `ruff --fix` import-sort cleanups in `scene_tools.py` /
  `aesthetic_engine.py`; frozen budget ratcheted down
  (src E401/I001 -> 0).

## [0.1.2] - 2026-09-22

> First real-Maya verification round: everything below was found by
> running the shipped 0.1.1 code against a live Maya 2024 GUI session.
> The stub suite was green on all of it — each fix ships with the stub
> modeling the real semantic that was missing. A second live pass (T-18a)
> re-verified the whole gui tier on Maya 2024.0.0.4640.

### Fixed

- `create_module(overwrite=True)` now invokes the old module's
  `_mcp_teardown` hook before evicting it from `sys.modules`; the
  injected helper ships an idempotent teardown that disconnects the Qt
  `newConnection` signal, deleteLater's the listener and sockets, and
  restores stream capture. Reconnect-time helper reloads no longer orphan
  a listening `QtCommandServer` (upstream #4, D-058).
- Port-type probing switched from `1+1` to the bilingual
  `eval("1/2")` payload — Python 3 answers `0.5`, anything else
  classifies MEL. Live-verified on Maya 2024: a real MEL port replies
  with a syntax-error body (MEL `eval` wants a command string), which
  still classifies correctly — the Script Editor sees at most one
  error line per probe. Ports that answer as non-Python join a
  session-level permanent exemption set (lifted only when the port
  leaves LISTEN), ending the periodic re-probe spam (upstream #1, D-059).
- Probe filtering productized: `MAYA_MCP_INCLUDE_PORTS` /
  `MAYA_MCP_EXCLUDE_PORTS` env vars (or the `SessionManager`
  `include_ports` / `exclude_ports` ctor args) bound which discovered
  ports are probed at all.
- `maya_mcp_helper` refuses injection on Maya < 2023 (Python < 3.9)
  with an actionable message, and missing `ast.unparse` degrades to
  no-result-capture instead of `AttributeError` (upstream #3, D-060).
- `serverInfo.version` now reports the product version
  (`importlib.metadata.version("mcp-for-maya")` with a `__version__`
  source-tree fallback) instead of leaking the FastMCP framework
  version (D-060).
- The `_bootstrap` hot-update path now logs a failing `_mcp_teardown`
  carried in `create_module`'s `warning` field instead of dropping the
  response on the one path that triggers the hook (D-065/N1).
- `_bootstrap` hot-update now surfaces a failed `create_module` — the
  `module_create_failed` error arrives inside the result payload (the
  native commandPort wrap), and it was swallowed behind a false "module
  updated" log (N7). It now raises `MayaExecutionError` like
  `write_module` does.
- Bootstrap no longer rewrites a >10K helper module on every connect:
  the injected module's `_mcp_source_sha` stamp (a content hash of the
  helper source, self-stamped at inject time — no manual marker to
  forget) is compared first and the hot-update write is skipped when it
  matches. The big write is what tripped the commandPort stale-response
  quirk and intermittently stranded the just-started Qt server (connect
  refused on a live bind); skipping it removes the flake. A bounded
  connect+ping retry still covers genuinely slow Qt servers (T-18a,
  live-verified).
- Fallback hygiene: when the Qt channel is unavailable, the bootstrap
  reaps the orphan Qt listener it just started (a pre-existing listener
  is left alone — it may serve other clients), and the dedicated
  commandPort — on either the explicit native branch or the fallback
  path — is closed on `disconnect()` instead of leaking (T-18a).

- `execute_code` coerces `result_type` to `ResultType` at the client
  entry — bare `"JSON"` strings passed by `scene_tools`/`visual_tools`
  crashed with `'str' object has no attribute 'value'`, taking down the
  entire `scene_*` surface and both visual tools on real transports
  while the stub suite stayed green (D-046). Invalid values now raise
  `InputValidationError` instead of `AttributeError`.
- `scene_snapshot`/`scene_review`: removed a dead MItDag preamble that
  ran `MSelectionList.add("*")` + `getDagPath` — the wildcard matches
  non-DAG nodes on real Maya and `getDagPath` raises
  `TypeError: item is not a DAG path`.
- `scene_rollback`: the S2 scene rebind calls `cmds.file(rename=...)`
  alone — real Maya rejects flag combos with `-rename` ("the -rename
  flag must be used by itself"), which previously left the scene bound
  to `cp_*.ma` with `rebind_failed`.
- Visual capture: `MImage` resolves across Maya API layouts
  (`maya.api.OpenMaya` on ≤2024, `maya.api.OpenMayaUI` on 2025+). The VP2
  kFloat readback now asks for RGBA at the source
  (`readColorBuffer(img, readRGBA=True)`) and lets `writeToFile` do the
  float→byte conversion — the `floatPixels()` pointer-wrap path was
  removed entirely because `MScriptUtil` no longer exists in Maya 2024
  (D-056⑤; `convertPixelFormat` is a C++-only API and is never called).
  Row orientation stays under the assertion-pinned
  `_VP2_READBACK_BOTTOM_UP` constant — re-pinned to `False` on
  2024.0.0.4640, where readColorBuffer hands back top-down rows (T-18a).
  When neither module provides `MImage`, tools return a structured
  `capture_unsupported` error instead of `AttributeError`.
- Runtime `__version__` matches `pyproject.toml` (was 0.1.0 vs 0.1.1).

### Docs

- README (bilingual) + `docs/testing.md`: dual-runtime support matrix
  (host Python >= 3.10; injected helper needs Maya >= 2023 / Python >=
  3.9; verified on Maya 2024) and a multi-instance commandPort section
  covering per-instance topology, auto-scan vs `add_session`, and
  userSetup.py persistence (upstream #5, D-060).
- `docs/upstream-issue-status.md` maps the six upstream open issues to
  this fork's disposition, fix version, and verification status;
  human-gated comment drafts live in
  `docs/upstream-issue-response-drafts.md` (D-064).

### Testing

- New `gui` + `human_verify` markers (`--strict-markers` now enforced):
  the live-GUI tier env-probes for a reachable framed session and skips
  cleanly without one; `human_verify` holds explicit manual-confirmation
  skeletons — agents execute and leave evidence, sign-off is human
  (D-049a).
- Presence-baseline ratchet (D-049b/D-056①): `tests/maya_stub/
presence-baseline.json` collected on live Maya 2024 + allowlist +
  auto-diff tests — a stub symbol missing from real Maya now fails the
  build unless explicitly allowlisted with a reason. (Renamed from
  signature-baseline: cmds builtins carry no inspectable signature, so
  presence + method lists are the auditable contract.)
- Stub honesty: `ls` string patterns filter by name and `*` never
  crosses the namespace `:`; `cmds.file(rename=...)` enforces the
  standalone-flag constraint; `MSelectionList.add("*")` appends a
  non-DAG sentinel so `getDagPath` raises like real Maya.
- `execute_code` regression tests cross the real transport seam
  (fake reader/writer, wire-payload assertions) on both channels —
  closing the mock-the-transport gap that shipped the 0.1.1 defect.
- The `mayapy` tier initializes `maya.standalone` once per session;
  bare mayapy hard-crashes on `import maya.api.OpenMaya` without it.

### Known issues

- mayapy / `maya -batch` are environment-blocked on at least one dev
  box (native access violation / hang) — Tier-2 substance was verified
  through the live GUI session instead; see docs/testing.md.
- Multi-client rendering verification (Inspector/Claude Code/Codex
  seats) remains pending user environments.
- Maya 2025/2026 coverage absent — the `MImage` dual-layout fix is
  written for them but untested there.

## [0.1.1] - 2026-09-19

### Fixed

- `scene_render_preview`/`scene_viewport_snapshot` camera switching uses the `modelPanel`
  named-argument API instead of `cmds.lookThru`'s ambiguous positional forms; the
  single-argument fallback path is removed (D-039).
- `compute_lighting_quality_score` no longer raises `KeyError` on lights whose names
  match no role keyword (D-038; module stays dormant — zero production references —
  pending the T-06 consolidation decision).
- `scene_review` overlap and conflict checks, and `scene_plan` near-miss: the parent-child
  exclusion now uses a DAG-path prefix test instead of basename substring matching —
  sibling names like `GEO_wall`/`GEO_wall2` are correctly flagged again in all three
  dimensions (D-037).
- Native commandPort client: commands now carry the mandatory `\n` terminator (the
  channel executes on newline — without it a command parked in Maya's buffer until the
  next send); a dropped/closed connection now raises `MayaUnavailableError` instead of an
  execution error or a silent empty result, matching the Qt channel's typed errors (D-041).

### Testing

- Stub GUI surface: `modelPanel` added; `modelEditor`/`modelPanel` camera edits resolve
  node names; `lookThru` rewritten type-disambiguated (both arg orders, like the real
  command) with a warn-by-default / strict-on-demand policy for unclassifiable args
  (D-039).

## [0.1.0] - 2026-09-19

### Added

- Scene-intelligence layer on top of the upstream connection stack: 13 scene tools (snapshot / inspect / measure / assert / validate / checkpoint / rollback / checkpoint_list / camera_create / camera_orbit / aesthetics / review / plan) plus 2 GUI-only visual tools (scene_viewport_snapshot, scene_render_preview) — 20 MCP tools total.
- ICEV (Inspect-Compute-Execute-Verify) workflow enforced in server instructions; two experimental agent process cards under `skills/` (icev-workflow, scene-review-playbook).
- Unified pipeline across all tools: argument validation, per-session token-bucket rate limits, warn-only pattern scan, independent JSONL audit log.
- Transactional safety: exportAll in-memory checkpoints with whitelisted filenames, automatic safety snapshot before rollback, explicit scene rebind.
- Qt framed working channel (length-prefixed frames, up to 16 MiB) with a minimal native commandPort fallback for headless sessions.
- `maya_setup_guide` (diagnose / install / guide / uninstall) with idempotent marker-block merge into userSetup.py and timestamped backups.
- Project docs: CHANGELOG.md, CONTRIBUTING.md, SECURITY.md, docs/threat-model.md, docs/testing.md, dual README (中文 + English).
- GitHub Actions CI: a lint job enforcing the frozen ruff budget (`.github/ruff-baseline.json`, ratchet-down-only) and a pytest matrix over ubuntu/windows x CPython 3.10/3.x; a release workflow on `v*` tags (test -> build -> publish via Trusted Publisher, `pypi` environment, PEP 740 attestations); Dependabot for GitHub Actions.

### Changed

- Distribution renamed to `mcp-for-maya` (import package stays `maya_mcp_server`); console scripts are now `mcp-for-maya` plus `maya-mcp-server` as a compatibility alias; project URLs point to Xxx91n/mcp-for-maya.
- README rewritten: honest three-tier blender-mcp comparison, code-sourced numbers (20 tools, 11 audit checks with real weights, CoS figure attributed to its paper), a real `skills/` section, zero-telemetry statement, and a versioning policy.
- Two-layer error contract: host-side failures surface via MCP isError with a code prefix; Maya-side results return `{error:{code,message,suggestion}}`.

### Fixed

- JSON-serialized argument passing across scene tools (closes the string-interpolation injection surface in scene_validate / scene_measure / scene_assert).
- scene_checkpoint now snapshots in-memory state via exportAll instead of copying the last saved file; rollback whitelists basenames and rebinds the scene path explicitly.
- World-bbox math unified on the 8-corner transform for rotated objects.
- scene_review check list, weights, and sampling limits aligned to the implementation.
- add_session now uses the post-bootstrap dedicated-port client; Qt channel rewritten to event-driven reads with per-connection queues.
- Qt working channel maps the whole `ConnectionError` family (RST/FIN/aborted/refused) to `MayaUnavailableError`, fixing the Windows-only `test_connection_closed_raises_unavailable` failure (WinError 64).

### Removed

- Phantom references: LOGLEVEL env var, scripts/secrets.py, scripts/dependency.py, and the "4 Codex Skills" README promise (replaced by the real `skills/` cards).

# Shuyan UI Updates and User Guide

Updated: 2026-10-22  
Change label: **Shuyan UI update**  
Scope: Review, project terminology management, Normalize (step A), research-question organization (step B), evidence comparison (step C), checkpoint history, Check fidelity, and Explore evidence, built on Haoran's checkpoint import and UI integration version.

This document describes implemented local changes, operating instructions, and limitations. It is not a new scientific analysis and does not replace the original bundle instructions. For the complete import/export procedure, see the [Checkpoint Transfer User Guide](checkpoint-transfer-user-guide.md).

## 1. Comparing the Haoran and Shuyan versions

| Item | Haoran comparison version | Shuyan modified version |
|---|---|---|
| Current local address | `http://127.0.0.1:8021` | `http://127.0.0.1:8019` |
| Code directory, relative to 10:19 | `haoran/living-evidence-checkpoint-import-and-ui-integration-2026-10/` | `living-evidence-checkpoint-import-and-ui-integration-2026-10/` |
| Comparison data directory | `checkpoint-import-validation/haoran-comparison/stores/` | `checkpoint-import-validation/stores/` |
| Suggested comparison project | `glp-1-cancer-import-test-2026-10-19` | The same project name, or explicitly identify Local Preview |

Ports describe this local session, not product versions. The two stores are independent; edits do not synchronize automatically.

Before comparing:

1. Use the same bundle and corresponding checkpoint on both sides. Source `normalize/v8` starts at local `normalize/v1` after import; local v6 is not source v6.
2. Check the active data version and refresh Review. Start with read-only inspection; do not rerun Normalize merely to access existing results.
3. Distinguish project data from browser drafts. Different ports are different browser origins, so drafts are not shared. Separate stores also keep saved edits separate.
4. Record the port, project, active version, filter, and report time with comparison screenshots or notes.

## 2. Before-and-after overview

| Area | Haoran comparison version | Implemented Shuyan update | User benefit |
|---|---|---|---|
| Review scope | Complete claim list grouped by study | Defaults to Needs review; retains All claims and progress filters | Prioritizes tasks while retaining all evidence |
| Review reasons | No clear per-claim reason display | Displays saved review reasons | Explains why a claim needs attention |
| Source evidence | Raw Markdown, including visible `#` markers | Renders headings, paragraphs, lists, and tables; retains locatable quote highlights | Makes source comparison easier |
| Claim submission | Export reviews JSON, then import it | Adds Save reviews to project; retains export/import | Supports direct submission and offline handoff |
| Field terminology checks | Inline validate / relabel / merge beside provisional codes | Uses a Check terminology dialog in ordinary Review | Separates field mapping decisions from shared concept edits |
| Terminology management | Vocabulary controls and edit export distributed through Review | Adds project-level advanced management, associated expressions, previews, and saving | Centralizes inspection, renaming, and merging without changing other projects |
| Terminology export | Export vocab edits produces proposed changes | Adds Export change history and Export complete library and mappings | Preserves both change history and complete saved state |
| Normalize A | Run normalize, BioPortal option, and technical results | Separates first-run and existing-result states; shows version, summary, and tasks | Makes imported progress understandable |
| Rerunning | Run form immediately visible | Existing-result rerun controls are collapsed in a separate card below advanced management | Reduces accidental reruns |
| Organize questions B | Run controls and raw JSON summary | Saved-result metrics, searchable question browser, evidence details, and exclusion reasons | Lets users inspect how claims were organized before continuing |
| Compare evidence C | Raw cluster/pair counts | Searchable evidence groups, opposing-effect priority, category filters, and expandable findings | Makes comparison results inspectable rather than just reporting successful execution |

**Additional implemented updates:** Checkpoints now uses responsive cards with recorded summaries and expandable details. Check fidelity now shows saved assessment coverage and searchable study/statement details on every visit instead of showing only a just-run JSON response.

The existing checkpoint format and overall normalization objective remain. Interface changes do not adjudicate claims, resolve normalization tasks, or run scientific analyses merely by opening a page.

## 3. Review: make two distinct judgments

### 3.1 Choose what to inspect

| Interface label | Meaning |
|---|---|
| All claims | Every extracted claim, including unflagged claims |
| System needs review / Needs review | Claims with saved `needs_review=true`; a browser verdict does not remove the original system flag |
| Awaiting verdict | System-flagged claims without a verdict |
| Flagged for follow-up | Claims given the human verdict flag, requiring further attention |
| Verdict recorded | Claims given approve or reject |

Progress combines saved project judgments with current browser drafts. **A recorded verdict is not necessarily saved, and system flags are not the remaining human task count.** Flagged items remain follow-up work.

Example from the original imported state:

- 109 accepted studies; 56 have claims and 53 have no extracted claims available for review.
- 1,663 claims in total; 1,083 are system-flagged across 55 studies.
- Needs review therefore lists 55 studies; All claims lists 56. The unflagged study has not necessarily been approved by a person.
- Counts can change after restoring versions, rerunning stages, or editing data. These examples are not hard-coded interface totals.

### 3.2 Check whether the claim was extracted correctly

1. Read the reasons under **System marked this claim for review**.
2. Compare extracted fields on the left with **Source evidence** on the right. Markdown improves presentation; highlighting assists navigation and does not establish correctness. Quotes spanning rendered text nodes may not highlight completely.
3. Set **Claim extraction verdict**: approve for an acceptable extraction, reject for an unacceptable extraction, or flag when uncertain. Add reasons for rejection, uncertainty, or corrections.
4. Use **protocol relevance** for the separate scope decision; retain the machine judgment when appropriate. Leave **correct finding** empty when no correction is needed. It currently parses free text for numeric values, CIs, and notes; it is not an arbitrary field editor.
5. Click **Save reviews to project** and wait for **Saved to project**. A successful save updates the review overlay and creates a review-import checkpoint.

**Export reviews** remains available for backup and offline handoff, with **Import reviews** available on the Review page. Unsaved clicks remain browser drafts. An error or conflict is not a successful save. The optional whole-study verdict does not automatically fill individual claim verdicts.

### 3.3 Check whether the standard term expresses the source accurately

1. Click **Check terminology** beside Population, Intervention, Comparator, or Outcome.
2. Inspect the original expression, field quote, current standard term, available definition, and code.
3. Choose whether the current term is accurate, select a different existing term for this field, or leave it uncertain for follow-up.
4. A replacement is required only when changing the term and must belong to the same dimension. An uncoded field cannot be confirmed; assign a term or leave it uncertain.
5. Click **Save field decision to project** in the dialog and check its feedback.

This save concerns one field of one claim and is separate from the claim-verdict save. Confirming a mapping **does not** validate the shared vocabulary entry. Original source text and extracted expressions are preserved.

## 4. Normalize A: inspect results, address tasks, and rerun when needed

### 4.1 Use the page according to its state

- **First run:** Start terminology matching explains the inputs and expected output.
- **Existing results:** saved results, the active Normalize version, and report time are displayed without requiring a rerun.
- **Outstanding tasks:** concept confirmation, missing required codes, and incomplete processing are shown. Completion failures remain directly visible rather than collapsed.
- **Current checks passed:** a continuation link to Organize questions is available.

In the original bundle report, 1,509 claims are protocol-specific: 1,075 met readiness criteria and 434 did not, including 9 missing required codes and 425 requiring semantic review. Another 143 claims are out of scope and 11 are uncertain; all remain available in the complete claim set.

**Readiness is not human approval. The 434 Normalize tasks are distinct from the 1,083 system-flagged Review claims.** Counts reflect the saved report and current data; edits can make the report outdated.

### 4.2 Distinguish the three actions

| Action | Purpose | Model execution |
|---|---|---|
| Review claims and concepts / View claim and source | Inspect evidence and record judgments; the latter locates a specific claim | None |
| Check completion conditions again | Validate the saved report and claims fingerprint | None; does not regenerate the report |
| Start / Rerun terminology matching | Execute Normalize, update data, and create a checkpoint | May call configured external services |

Subsequent Normalize runs reuse human mappings only when claim content identity, the original expression, and the available target entry satisfy the checks. Human uncertain decisions remain semantic tasks. **Saving does not immediately recompute readiness.**

### 4.3 Page order and run settings

Results and tasks → blocking claim list → **Advanced terminology management** → separate **Need to update results? Rerun terminology matching** card → data-version controls and technical details.

Rerun controls are collapsed for existing results. BioPortal is under **Advanced settings for the next run** and affects only the next execution. It does not establish how saved results were produced, change data merely by being selected, or replace human judgment. Configure the required services before running.

## 5. Advanced terminology management: maintain shared concepts centrally

Open **Normalize → Advanced terminology management → Manage project terminology library**.

Management covers four PICO dimensions plus data sources and confounders. “Shared” means multiple claims within this project reference a concept; edits are not automatically published to other projects.

### 5.1 Inspect and search

- Search standard names, codes, or original expressions. The first 60 matching concepts are shown; narrow the search as needed.
- Expand a concept to inspect its name, code, definition, status, origin, associated study/claim/field records, original expressions, and recorded quotes.
- Follow a source link to the claim in Review. Identically named concepts in different dimensions remain separate.
- Missing definitions appear as unknown / Not available. Their presence does not mean the original project's complete vocabulary was reconstructed.
- Uncoded expressions are listed separately and link to Review for field-level assignment.

### 5.2 Edit and save

| Action | Use case | Scope |
|---|---|---|
| Change display name | Improve the name while preserving meaning | Shared entry within this project |
| Confirm shared concept definition | Confirm an existing definition after inspection | Shared entry status; unavailable without a definition |
| Merge equivalent code into another | Two codes in the same dimension represent the same concept | Current references to the source code move to the target |

Only inputs relevant to the selected action are displayed. Enter a reason, click **Preview change**, inspect affected uses and the retained target, then confirm saving.

A merge retains the old-code redirect, updates associated fields to the target code, and adds the old label/synonyms to the target. Similar concepts with different scope should remain separate. Original paper expressions stay unchanged. Other projects' installed vocabulary is not edited.

Project terminology data and change history are stored in `_audit/terminology.json`. Subsequent Normalize runs use the project vocabulary. Checkpoint and bundle exports contain the state saved in the selected snapshot; exporting an earlier snapshot does not automatically include later edits.

### 5.3 Export both records

- **Export change history:** timestamps, reasons, before/after values, field decisions, and affected uses.
- **Export complete library and mappings:** the current project vocabulary, old-code redirects, original-expression/code mappings, field decisions, project identifier, and revision.

Exports reflect saved state, not unsubmitted browser drafts. A complete export covers the catalog and mapping records available to the application; missing source definitions remain explicitly missing. Automatic reimport of these vocabulary JSON exports is not implemented.


## 6. Organize evidence by research question (Step B)

Open **Synthesize evidence → Organize questions** (`/store/<project>/canonicalize`). This step groups eligible claims by their coded Population, Intervention, Comparator, and Outcome. It does not pool effect sizes or decide whether studies are suitable for a meta-analysis.

### 6.1 Read existing results

1. Check the active Canonicalize and Normalize versions at the top. Opening the page reads saved results; it does not run grouping.
2. Read **Claims included in saved questions**, **Claims excluded from this run**, and **Research questions**. Quantitative and narrative claim counts are separate. Unique claim references are counted across questions, so hierarchical grouping does not inflate the overall included total.
3. Search by standard term, code, question ID, or study title. Filter by provisional/validated coding status. Questions are paginated, 20 per page.
4. Click a research question to inspect its PICO names and codes, associated studies, quantitative/narrative evidence, findings, and coding status. Generate Review when needed, then use the source-review link.
5. Inspect **Excluded from this grouping run**. Excluded claims remain in the project. Each is counted under its first exclusion condition, not every possible issue.

**Provisional** indicates that at least one contributing claim lacks validated coding status. **Validated** is a coding status, not human approval or proof of correctness. A question with one claim is not evidence of agreement between studies.

New grouping runs save `canonicalization-report.json`, including the run summary, input fingerprint, exact excluded claim IDs and reasons, selected roles, and question IDs. Earlier runs may provide only exclusion counts. The page explicitly marks missing historical per-claim records rather than reconstructing them from today's data. Changed input files trigger a historical-result warning when a saved fingerprint is available.

### 6.2 Create or update groups

For a project without saved questions, use **Organize research questions**. With existing results, expand **Update research-question groups** and use **Rebuild groups**. This writes new groups and creates a checkpoint; it does not fix terminology.

Advanced settings optionally include broader outcome concepts and restrict claim roles. Select no roles to include all roles. Broader-concept rollup may place a claim in multiple questions.

When Normalize is blocked, **Allow incomplete normalization (audited override)** permits exploratory continuation and requires a reason. It does not resolve the gate, validate concepts, or bypass other content and verification exclusions. The saved override reason and incomplete-normalization warning remain visible. Continue to comparison only with this limitation understood.

### 6.3 Example counts and their boundaries

One observed exploratory run produced 1,296 included claims (955 quantitative and 341 narrative), 367 exclusions, and 975 research questions (970 provisional and 5 validated). The exclusions were 143 out of scope, 11 uncertain relevance, 64 insufficient content, 25 verification mismatches, and 124 unsupported. These are run-specific observations, not fixed product totals. The 64 content exclusions differ from the 66 claims with insufficient content overall because routing counts only the first applicable exclusion.



## 7. Compare evidence across studies (Step C)

On the updated service (8019), **Compare evidence across studies** replaces the raw Mismatch summary with a browser of the saved `mismatch/map.json`. The comparison service on 8021 remains unchanged. Opening or searching this browser does not rerun calculations or save scientific decisions.

- The summary order is **Research questions → Evidence groups → Groups with opposing effects**, with research questions at the left. Click the opposing-effect count to inspect those groups. All groups remain available, with opposing effects first by default.
- Search topics, study titles, codes, or claim IDs; filter the comparison category. Results use 20 groups per page. Expand a group to see its research questions and the associated quantitative findings.
- Compare effect measures, estimates, confidence intervals, and derived numeric directions. Follow **View source evidence** to inspect the claim in Review. Different effect measures are not interchangeable.
- **Opposing effects** means both increase and decrease appear under the current numeric rules. **Same direction** does not establish evidence quality. **Single finding**, **Mixed / unclear**, and **Insufficient information** remain separate categories. A confidence interval spanning the null does not prove absence of an effect.
- Groups use linked similarities: two questions in a group need not be directly similar to each other. Narrative claims are not included in the numeric comparison. This is not a meta-analysis.
- **Calculation details** contains pairwise-comparison counts. **Update comparison** contains rerun and PICOS-filter controls. Filtering selects questions without running clustering. Running an action saves a project version.
- Results produced with incomplete normalization remain exploratory; inspect the normalization status and exclusions before drawing conclusions.


## 8. Versions, operation, and troubleshooting

- Restoring a checkpoint restores working data and can restore or remove terminology edits made after that snapshot. Save or export work to retain before restoring.
- Saves from old pages check the revision and reject overwriting changed project or vocabulary data. Export old drafts before loading current data and resolving conflicts.
- `markdown-it-py>=3.0` was added to `pyproject.toml`. Install dependencies in the **Python environment actually running the relevant port**, not only a separate test environment.
- Restart the relevant service after Python changes, then refresh. Web routes refresh Review artifacts; downloaded HTML remains an offline snapshot.
- Port 8019 previously returned a 500 error because its runtime lacked `markdown-it-py` when advanced management refreshed Review. The dependency was installed and the original URL verified. This was not a bundle-import failure.

## 9. Validation and current limitations

The relevant regression suite passed 147 tests, covering Review, project terminology edits/exports, revision conflicts, reuse of human mappings during Normalize, and checkpoint-bundle import/export. Browser checks covered the terminology dialog and advanced search/associated records. Test saves and merges used temporary fixtures, not scientific adjudications of production claims.

The question-browser regression run passed 23 tests (including stage and canonical grouping coverage). The comparison-browser and stage-page regression run passed 15 tests, covering saved-result rendering, category filters, pagination, escaping, and read-only browsing. These are separate test runs and should not be added together as a unique test total. The 8019 comparison URL returned HTTP 200 and displayed the saved 429 groups and 7 opposing-effect groups.

Current limitations:

- No live execution-progress page; first-run and existing-result states are implemented.
- Saving does not automatically regenerate the completion report; a read-only check is not a Normalize rerun.
- Missing definitions are not automatically retrieved from BioPortal; the interface does not guarantee every ontology mapping is correct.
- No cross-project vocabulary publication UI, automatic vocabulary-export reimport, or comprehensive multi-user permissions system.
- Comparison results are saved snapshots. This browser does not automatically check whether upstream edits made them outdated; rerun comparison after relevant grouping changes.
- Comparison grouping and direction rules are existing algorithms; presentation changes do not validate their scientific assumptions.
- **correct finding** remains free text; separate structured numeric/CI editors were not added.
- The question browser and study-comparison browser display saved results; these presentation changes do not rerun models or resolve scientific disagreements.

## 10. Main implementation files

| File | Change |
|---|---|
| `src/living_evidence/tools/review/template.html` | Filters, counters, reasons, Markdown display, highlighting, field dialog, direct saving |
| `src/living_evidence/tools/review/generate.py` | Injects reasons, rendered source, project terminology, and saved reviews |
| `src/living_evidence/tools/review/terminology.py` (new) | Project catalog, mappings, revision checks, edits/merges, audit, run vocabulary |
| `src/living_evidence/webapp/routes/terminology.py` (new) | Management page, save APIs, two exports, direct Review save |
| `src/living_evidence/webapp/templates/terminology.html` (new) | Advanced terminology-management interface |
| `src/living_evidence/webapp/templates/stages/normalize.html` | Step A states, results, tasks, management, and rerun controls |
| `src/living_evidence/webapp/routes/stages.py` | Loads Normalize, question-browser, and comparison-browser context; checks the saved gate |
| `src/living_evidence/tools/canonical/presentation.py` (new) | Saved-question browser, metrics, filters, exclusions, and input-change warnings |
| `src/living_evidence/tools/canonical/rollup.py` | Records exact exclusions and grouping report for new runs |
| `src/living_evidence/webapp/templates/stages/canonicalize.html` | Step B result browser, evidence details, override warnings, and collapsed rebuild controls |
| `src/living_evidence/tools/mismatch/presentation.py` (new) | Read-only group browser, category summaries, search, and pagination |
| `src/living_evidence/webapp/templates/stages/mismatch.html` | Step C summaries, expandable findings, source links, and comparison controls |
| `tests/webapp/test_question_browser.py`, `tests/webapp/test_comparison_browser.py` (new) | Saved-result browser regression coverage |
| `src/living_evidence/webapp/routes/overview.py` | Refreshes Review artifacts when served |
| `src/living_evidence/tools/pipeline/normalize_run.py` | Project vocabulary, valid human mappings, and uncertain mapping tasks |
| `src/living_evidence/webapp/app.py` | Registers new routes |
| `src/living_evidence/tools/fidelity/presentation.py` (new) | Saved assessments, coverage from study records, search, pagination, active version and Review availability |
| `src/living_evidence/webapp/templates/stages/fidelity.html` | Persistent results, zero-coverage warnings, statement details, source links and collapsed rerun controls |
| `tests/webapp/test_fidelity_browser.py` (new) | Saved/missing/empty results, filters, pagination, escaping and read-only viewing |
| `src/living_evidence/webapp/templates/stages/dashboard.html` | Final-step layout, visible open/update actions, saved preview, snapshot limitations, and collapsed technical build result |
| `src/living_evidence/webapp/templates/checkpoints.html` | Responsive history cards, recorded summaries and restore identification |
| `pyproject.toml` | Markdown-rendering dependency |
| `tests/webapp/test_terminology.py` and related tests | New and extended regression checks |

## 11. Suggested comparison walkthrough

1. Open the same project on both ports and select the corresponding imported Normalize v1.
2. Compare Review: complete list versus the updated default task view; inspect reasons, Markdown source, and All claims.
3. Compare the same Outcome: old inline validate/relabel/merge controls versus Check terminology.
4. Inspect advanced management in the updated version and expand all uses of a code. Read-only inspection requires no submission.
5. Compare Normalize: the old run form versus existing results, tasks, management, and collapsed rerun controls.
6. Compare B: inspect saved question metrics, search, associated evidence, exclusion records, and override warnings. Use matching run settings when comparing counts.
7. Compare C: inspect the question-first summary, opposing-effect filter, group details, and source links against the original JSON summary.
8. Use a separate test project for saves, merges, or reruns, recording the resulting version and operation in comparison notes. Keep the original 8021 baseline unchanged.

## 12. End-to-end user walkthrough

1. Import a checkpoint into a new project; confirm the source checkpoint and local version. An imported Normalize result does not require another model run to be visible.
2. Open Review. Start with Needs review, compare claims against rendered Source evidence, and save claim verdicts to the project. Use All claims when auditing the complete evidence set.
3. Separately check each relevant field's terminology. Save an accurate/reassigned mapping or leave uncertainty explicit. Use advanced terminology management only for project-wide concept maintenance; preview shared changes and export history/full records when needed.
4. In Normalize A, inspect the saved report, outstanding tasks, and completion checks. Run matching only when a new or updated result is intended.
5. In B, organize eligible claims, inspect questions and exclusions, then continue. An incomplete-normalization override is an audited exploratory choice, not gate completion.
6. In C, inspect research-question and evidence-group counts, open opposing-effect groups first, compare the underlying findings, and return to source evidence. Then inspect saved Check fidelity assessments as described in section 14.
7. Save/export work before restoring versions. Export a checkpoint containing the intended saved changes for transfer. Browser drafts and an older snapshot do not automatically contain later edits.

For the observed 975-question comparison, 975 × 974 ÷ 2 = 474,825 pairwise comparisons produced 429 connected groups, including 7 with opposing effects. The remaining 422 groups must not be described as 422 confirmed agreements: single findings, mixed results, and insufficient information are distinct categories. The summary order is **975 Research questions → 429 Evidence groups → 7 Groups with opposing effects** for that saved run.


## 13. Checkpoint history and recovery update (2026-10-22)

The 8019 **Checkpoints** page now uses responsive cards instead of placing complete configuration and count dictionaries in a wide table. Each card shows the stage, version, original saved timestamp and offset, and selected recorded metrics. Long content wraps within the card; complete JSON has a bounded scrolling area.

Summary numbers come exclusively from that checkpoint's saved `counts`. They are not copied from current project data or inferred from other versions. Missing fields display **Summary not recorded**, while a recorded numeric zero remains zero. For question grouping, quantitative and narrative inclusion counts are shown separately; no invented combined count is substituted. Unrecognized statistics remain available in details.

Expand **View checkpoint details** for all recorded results and run settings, then **Technical details** for the complete recorded counts/config JSON. Incomplete-normalization/override metadata remains visible on the card when recorded. Historical timestamps retain their original timezone offsets rather than being silently converted.

Expand **Restore this checkpoint…** and verify the stage, version, and timestamp before pressing the specific restore button. Restoration replaces working data, creates a safety checkpoint first, and may require downstream reruns. Merely opening details does not restore data. **Export bundle** continues to the existing checkpoint selection/export flow.

Implementation: `src/living_evidence/webapp/templates/checkpoints.html`. Regression coverage: `tests/webapp/test_checkpoint_presentation.py`, checking saved metrics, missing values, recorded zero, escaping, full long content, and read-only viewing. The checkpoint-presentation and stage-page run passed 15 tests. This changes presentation only; checkpoint calculation, storage format, restore behavior, and the 8021 baseline remain unchanged.

Checkpoint stage display names match the left navigation: **Find & screen**, **Extract evidence**, **Review claims**, **Normalize terms**, **Organize questions**, **Compare evidence**, **Check fidelity**, and **Explore evidence**. The underlying phase identifier remains visible for technical traceability and is unchanged in storage.


## 14. Check fidelity: saved assessment browser (2026-10-22)

**Check fidelity** now loads the current working version's `fidelity/map.json` on every visit, including after refresh or checkpoint restoration. Viewing results does not run models or alter studies. If detailed results are missing, the page says so and shows any available ledger summary separately; it does not manufacture study-level assessments.

1. Read the summary from left to right: **Not assessed → Studies assessed → Studies with flagged statements**. Coverage is derived from saved study records, not current project study totals. The assessed count includes recognized supported/overclaim/unsupported/caveat-omitted records; flagged records are a subset. Unknown categories remain explicit.
2. A run containing no assessed studies displays **No studies were assessed**. Zero flags in such a run is not a clean bill of health. Model mode and stage completion do not establish successful model evaluation.
3. Search titles, statements, IDs, or explanations and filter categories. Results use 20 studies per page, with flagged categories first.
4. Expand a paper to inspect its recorded statement, assessment, rationale, mapped claim IDs, source provenance, and note. Source links open the generated Review artifact; use **Open / generate Review workspace** if an artifact is not yet available. Missing explanations and mappings remain explicitly missing.
5. **Supported by extracted claims** is not an assessment of overall study quality. **Support not found in extracted claims** does not prove a paper is incorrect. **Potential overstatement**, **Important limitation omitted**, and **Not assessed** describe separate outcomes. Each study uses its most severe recorded statement category.
6. Expand **Update fidelity assessment** only when a new assessment is intended. Rerunning updates studies and creates a checkpoint, may call the configured model service, and may incur API usage. Without the configured judge, records remain unassessed. Viewing a saved version never triggers a rerun.
7. Use **Data versions and restore controls** to restore working data; this is not a read-only preview. Saved results are not automatically checked for staleness after upstream edits.

The check compares titles/abstracts with extracted claim briefs, not a fresh complete reading of every paper. Sources can be full text, abstract, or mixed. The page preserves this provenance and does not assert full-text coverage when absent. Technical summaries retain the artifact's original counts and stage-ledger counts separately.

Implementation: `tools/fidelity/presentation.py`, `webapp/templates/stages/fidelity.html`, and the Fidelity context hook in `webapp/routes/stages.py`. Verification passed 21 tests across the Fidelity browser, stage pages, and Fidelity runner, including missing/empty results, filters, pagination, escaping, and no-write browsing. This presentation change does not run Fidelity or modify the original 8021 comparison service.

The summary order is a layout choice only; it does not change saved values or assessment rules.

### 14.1 Verified implementation locations and data boundaries

| Location under `src/living_evidence/` | Change | Source of displayed data |
|---|---|---|
| `tools/fidelity/presentation.py` | Read-only saved-result loader; assessed/flagged/unassessed and unknown coverage; search; 20-study pagination | Current working `fidelity/map.json` study records |
| `webapp/routes/stages.py`, `_render` | Adds Fidelity context on both ordinary visits and run responses | Current project store and state |
| `webapp/templates/stages/fidelity.html` | Active version, coverage, notes, source provenance, checked statements, rationale and evidence links | Recorded assessments; active version and last-run time from project state |
| Source navigation | Direct mapped-claim link when Review exists; otherwise Generate Review workspace | Recorded mapped claim IDs and artifact availability |
| Technical summary | Preserves artifact counts and ledger counts separately | Original backend records, not invented replacements |

Flagged studies are a subset of assessed studies. Each saved study is counted once by its recognized verdict; multiple flagged statements do not inflate the study count. Unknown verdicts remain separate. Zero coverage, missing reasons and missing mappings are never presented as scientific success. The stage last-run time is not a newly inferred assessment timestamp. Restore changes working data; it is not a read-only preview. Upstream changes do not automatically refresh historical fidelity results.

The presentation change leaves `tools/fidelity/run.py`, `tools/fidelity/judge.py`, and the model adapter's judgment algorithm unchanged. No production assessments were rerun for this interface update. Verification on 2026-10-22 passed **21 tests** across `tests/webapp/test_fidelity_browser.py`, `tests/webapp/test_stage_pages.py`, and `tests/test_fidelity_run.py`. The original 8021 service was not modified.


## 15. Dashboard build details (2026-10-22)

The Dashboard page now places the original build-result JSON under a collapsed **Technical details** section at the very bottom of the page. Expand it to inspect the backend's recorded counts, output path, and tab list. Long output wraps and scrolls within the section. The build button, dashboard link, embedded dashboard, and next-step content retain their behavior. This is a presentation-only change in `src/living_evidence/webapp/templates/stages/dashboard.html`; no counts are changed and no dashboard is rebuilt merely by expanding details.


### 15.1 Explore evidence page layout

The page is marked **FINAL STEP · EXPLORE EVIDENCE**, with the heading **Your evidence dashboard**. When `dashboard.html` exists, the primary action is **Open evidence dashboard**, opening a new tab; the saved preview follows. **Open evidence dashboard** and **Update dashboard** are directly visible together at the top. The preview is followed by overview/checkpoint links and, after a build response, **Technical details** at the very bottom.

Without a dashboard file, the page offers **Generate evidence dashboard** and explains that missing upstream results can produce empty sections. A saved file establishes availability only: this page does not verify its source checkpoint, build timestamp, or freshness. A successful build response reports generation from current project files without claiming scientific completeness. Regeneration replaces the HTML artifact; it does not rerun upstream analyses or create an assessment by itself.

Implementation is limited to `src/living_evidence/webapp/templates/stages/dashboard.html`; backend counts and build logic are unchanged.

The final-step notice means the current workflow reaches its output here, not that the project is locked or scientifically complete. After saving upstream changes, rerun affected analyses before using **Update dashboard**. This button regenerates the HTML from saved data; it is neither a browser refresh nor an automatic upstream rerun.


## 16. Documentation audit (2026-10-22)

The implementation review checked the Fidelity presenter, the `_render` integration in stage routes, Fidelity and Dashboard templates, and Fidelity browser tests. The user instructions in the transfer guide now cover persistent Fidelity results and the final Explore evidence actions. This audit records implemented behavior, not proposed features or a new scientific analysis. It does not claim that the local server is currently running or that production results were regenerated.


### Step C visual consistency update (2026-10-22)

Compare evidence now uses the same synthesis-step caption, main heading scale, bordered summary cards, and responsive spacing as steps A and B. Research questions remain the leftmost metric. Search and category controls share a toolbar; group headings use compact assessment labels, with opposing effects highlighted. Existing-result run controls and version/restore controls follow the results. No counts, grouping rules, or saved assessments were changed.


### 15.2 Dashboard evidence-group presentation

The generated dashboard now uses short **Group ID · outcome** headings derived from available vocabulary labels. Groups with multiple outcome names explicitly say **Multiple outcomes**; missing labels retain their codes. Complete PICO questions and original labels remain in expandable lists. No generated clinical summary replaces the source concepts.

Groups with opposing effects appear first. The summary distinguishes recorded study/claim counts from claim rows matching the current role filter. Each row represents a claim, so a study can appear repeatedly. A labeled table shows study/claim, research conditions, effect measure, estimate, confidence interval, coding status, role, and source access when the Review artifact is available. Extracted-result agreement and headline-assessment availability are displayed separately. A single record is labeled **Single finding** rather than evidence of multi-study agreement.

Per-row effect plots are retained alongside the numeric table. Each plot uses an independent scale: the point is the estimate, the line is the confidence interval, and the vertical mark is the null. Positions and lengths must not be compared across rows; these are not a common-scale forest plot. Existing grouping algorithms, codes, effect values, and confidence intervals are unchanged. Presentation labels use installed vocabulary plus project-local overrides. Changes affect `tools/dashboard/template.html` and `tools/dashboard/build.py`; regenerate the HTML artifact to use the new presentation. Ten existing dashboard tests passed.


## 17. Whole-project restore and dashboard continuity audit (2026-10-28)

Stage versions are whole-store checkpoints, not independently composable result selections. The shared version panel now labels the action **Restore project to this checkpoint**, displays a persistent whole-project warning, and asks for confirmation identifying the phase/version. Inactive pointers say **Not active in this snapshot**, rather than suggesting the stage was never run historically. This changes the shared `_version_panel.html` in the 8019 source only.

The project inspected during diagnosis was currently restored to Normalize v1: 1,663 claims and 109 studies remained, but no current canonical questions, mismatch map, or fidelity map existed. Historical Fidelity v2, v3 and v8 each contained 975 questions, a mismatch map, and 109 Fidelity records. All those Fidelity records were unjudged, with recorded notes for judge unavailability or missing claims. These are observations of saved files, not proof that every disappearing-result event had the same cause. No historical snapshot was automatically restored or merged during diagnosis.

A regression test executes Fidelity with an offline fixture and verifies that canonical questions, mismatch results, and claims remain byte-for-byte unchanged. It also verifies that the existing dashboard file remains a snapshot until explicitly rebuilt and that a fresh dashboard payload can contain both synthesis and fidelity artifacts. The browser/stage suite passed 17 tests.

To continue smoothly, keep one working project state: organize questions, compare evidence, run Fidelity on that same state, and then update the dashboard. Do not restore a stage version merely to visit its page. A historical restore intentionally returns the entire project to that point; if continuation is needed, use that state consistently and rebuild affected downstream results. An unjudged Fidelity result remains unassessed even when a dashboard includes it.


### Consistent version-control placement (2026-10-28)

Find & screen, Extract evidence, Review claims, Normalize terms, Organize questions, Compare evidence, Check fidelity, and Explore evidence now share a bottom-of-page **Data versions and restore controls** card. Expand its heading to access controls. Existing phase selectors and whole-project restore confirmation are retained. Pages without phase selectors link to checkpoint history instead of inventing a stage version. The shared template is `_version_controls.html`; controls appear after results and technical details. This layout update does not restore data, execute models, or change checkpoint semantics.


Version-selector clarification: Review exposes recorded review-import and extraction checkpoints; Explore evidence exposes recorded Normalize, Organize questions, Compare evidence, and Fidelity checkpoints. A selector is shown even when only one saved version exists. Dropdown choices come from the reconciled checkpoint catalog. No Dashboard checkpoint or independent per-tab version is invented. Selecting and confirming restores the whole project; it is not a preview.

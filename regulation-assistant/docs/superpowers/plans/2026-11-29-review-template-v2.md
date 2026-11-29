# Review Presentation Template v2 Implementation Plan

> Execute inline after the evidence contracts stabilize. User supplied a confirmed visual reference and explicit preferences; preserve its source unchanged.

**Goal:** Reusable editable presentations follow the supplied black/green visual language, use concise slide narratives and readable original evidence.

**Architecture:** Artifact Tool authors a versioned native template. Runtime fills it from the same effective interpretation snapshot, with full provenance in notes and appendices.

**Tech Stack:** Bundled Artifact Tool for authoring/rendering/validation; current runtime template filler.

- [x] Read the complete preference document, inspect reference geometry/fonts/colors, and render the reference slide.
- [ ] Author v2 in `tools/build-review-template.mjs`, with cover, overview, topic, comparison, parameters, evidence, issues, matrix and flow layouts; retain v1 for previous export provenance.
- [ ] Update `backend/interpretation_exports.py` geometry, typography, version metadata, bottom conclusions and notes handling; use current summary/requirements without inventing a shorter interpretation.
- [ ] Include actual key graphics or tables where relevant, a large evidence layout, native parameter tables, full text in notes/appendices, and no unresolved export placeholders.
- [ ] Add template/export regression checks for exact colors, frame positions, editability, snapshot version, and long-content handling.
- [ ] Render every v2 layout and actual roof-strength export; inspect all pages and compare the reference. Run package/font/native-table validation with Artifact Tool import.
- [ ] Update template usage and product docs, commit source/assets, test template download and actual browser export.

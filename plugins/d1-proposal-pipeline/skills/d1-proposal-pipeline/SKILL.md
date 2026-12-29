---
name: d1-proposal-pipeline
description: >
  Turn architect floorplans into a D-One marked-up plan, takeoff, Entry/Mid/Premium
  quote and client proposal. Use when someone asks to mark up plans, count devices,
  build a proposal from drawings, or run the floorplan-to-proposal pipeline.
---

# D-One floorplan → proposal pipeline

Four stages, one command. Nothing is published, posted, or written to Odoo or D1Brain.

```bash
source ./env.sh   # optional; falls back to system python3
$PY plugins/d1-proposal-pipeline/skills/d1-proposal-pipeline/pipeline.py \
    plugins/d1-proposal-pipeline/skills/d1-proposal-pipeline/projects/<slug>/project.json
```

| Stage | Script | Output |
|---|---|---|
| 1 Markup | `floorplan_markup.py` | `<Floor>_marked.pdf` with movable `/Stamp` icons and the full D-One legend |
| 2 Takeoff | `floorplan_takeoff.py` | `takeoff.json` + `takeoff.xlsx`. Preview-edited stamps are matched by pixel similarity when `/Subj` is stripped |
| 3 Quote | `quote_builder.py` | `quote.json` + `quote.xlsx` |
| 4 Proposal | `proposal_builder.py` | self-contained `proposal.html` |

## Quoting rules (Darren, 26 Dec 2026)

- Equipment fallback sell = cost / 0.6 (40% GP)
- Labour sold straight at R1,250/h with **no markup**
- Design fee = 5% of equipment sell ex VAT
- VAT 15%; line prices are ex VAT unless labelled incl VAT

## Hosting and pricing sources

- Target proposal host: `https://proposals.d-one.co.za/<token>` (replaces Netlify)
- D1Brain is the upcoming line-item pricing source (`GET /d1brain/api/quoting/rulebook`)
- Until then, prices come from an optional Odoo snapshot (`D1_ODOO_SNAPSHOT`) and the wequote-budget pricelist / overrides

## Floorplan notes

- Rotated architectural PDFs (`rotation=270` and similar) are normalised with `page.rotation_matrix` so room labels match visual coordinates
- Room detection is case-insensitive (`Gym`, `Master Bedroom`, `TV Lounge`)
- After a human adjusts icons in Preview, re-run with `--from-stage 2`
- Flat / scanned plans with no stamps render vision tiles; `vision/tile_render.py` and `vision/postprocess.py` are the tiled-vision helpers

## Tests

```bash
python3 plugins/d1-proposal-pipeline/skills/d1-proposal-pipeline/tests/test_markup_fixes.py
python3 plugins/d1-proposal-pipeline/skills/d1-proposal-pipeline/tests/test_pipeline.py
```

`test_pipeline.py` skips fixture-backed cases when the 1 Sunset / Buchu PDFs are not on disk.

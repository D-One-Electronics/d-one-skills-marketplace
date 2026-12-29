# D-One floorplan → proposal pipeline

Four stages, one command. Nothing is published, posted or written to Odoo/D1Brain.

```
python3 pipeline.py projects/<slug>/project.json                 # stages 1-4, fresh markup
#   ... open the marked PDFs in Preview, move / delete / copy-paste icons, save ...
python3 pipeline.py projects/<slug>/project.json --from-stage 2  # re-count, re-quote, re-build HTML
python3 tests/test_markup_fixes.py                               # self-contained rotation + mixed-case tests
python3 tests/test_pipeline.py                                   # fixture-backed suite (skips if PDFs are absent)
```

| Stage | Script | Output |
|---|---|---|
| 1 Markup | `floorplan_markup.py` | `<Floor>_marked.pdf`: greyscale faded backdrop, invisible original text layer, every device a native `/Stamp`, FULL 20-icon legend. Rotated sheets are normalised with `page.rotation_matrix`. Room labels match case-insensitively. |
| 2 Takeoff | `floorplan_takeoff.py` | `takeoff.json` + `takeoff.xlsx`. Preview-edited stamps (stripped `/Subj`, re-encoded images) match by pixel similarity. No stamps → vision tiles (`vision/`) |
| 3 Quote | `quote_builder.py` | `quote.json` + `quote.xlsx`. Rulebook: sell = cost / 0.6, labour R1,250/h with no markup, design 5% of equipment sell, VAT 15% |
| 4 Proposal | `proposal_builder.py` | `proposal.html`: single self-contained file. Target host `https://proposals.d-one.co.za/<token>`. D1Brain is the upcoming line-item pricing source |

Project setup: `projects/<slug>/project.json`. House-style device rules: `house_style.json`.

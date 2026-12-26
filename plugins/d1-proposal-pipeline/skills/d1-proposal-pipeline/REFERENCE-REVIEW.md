# Generated proposal vs D-One's latest HTML proposals

## References inspected (read-only)
1. **1sunset.netlify.app** – live 1 Sunset proposal (2.59 MB, saved as `refs/1sunset.html`).
2. **d1buchu.netlify.app** – "Buchu — Technology Scope Proposal" (6.36 MB bundled JS slide deck, `refs/d1buchu.html`).
3. **d-one.co.za/share – "Whole-home audio proposal – 4 Sonos zones (VX80/VX82)"**, 30 Nov (latest active share; read from the 10 Dec local mirror `d-one-co-za-mirror`, because the SFTP login failed). The other active share ("Demo – D-One sample proposal") is an 851-byte placeholder.
4. **`/workspace/1sunset-todoo/1sunset-proposal-DRAFT.html`** – ToDoo's latest 1 Sunset draft (30 Nov) + its screenshots.
Screenshots: `refs/shots/`.

## What we found → what the pipeline does instead
| Reference issue | Seen in | Built-in improvement |
|---|---|---|
| No floorplans at all, or small colour plans you can't zoom | all 3 live pages; DRAFT | The client's own drawings in black and white with blue D-One icons, embedded. Click for a full-screen viewer (wheel / pinch / drag / +/− / Fit / Esc, prev/next floor). Room hotspots, zoom-to-room with the room outlined, room list with icon chips, legend shown (unused icons dimmed) |
| Fixed static Option A/B table; no way to mix | 1sunset | Entry/Mid/Premium cards side by side + system × level matrix (incl. "Not needed"); the totals, dock, room breakdown and sign-off payload all update live; the config is kept in the URL hash |
| No room-by-room view | all | Room cards grouped by floor, synced to the chosen levels, with a "View on plan" link per room |
| Care plans missing or not costed | all | Bronze/Silver/Gold (Essential/Premier/Elite) monthly fees and terms, kept separate from the install total; extras (5G failover, HVAC, gate/door) as toggles |
| External Google Fonts; tracking pixel / og asset 404 offline | Sonos share, DRAFT | Fonts, logo, photos and plans embedded as data URIs. Chrome test: 0 external requests, 0 broken images, 0 console errors |
| Live POST form to `d1-proposal-inbox.netlify.app` on a client page | Sonos share | No form, fetch or beacon anywhere in the file. "Save my selections" downloads a local .txt. "Accept & sign" builds the D1Brain sign-and-freeze payload (config hash) and shows it in sandbox mode only. Test asserts 0 non-GET requests |
| "[Client name]" placeholder left on a live page | Sonos share | Client/project come from project.json; the test-build banner says DRAFT / sandbox |
| Labour shown at R950/h (conflicts with the R1,250 rulebook) | Sonos share | Rulebook-driven: R1,250/h labour, R950/h only as the over-allowance rate; the tests check labour = hours × 1,250 and design = 5% |
| No print layout | all 4 | `@media print`: light A4 layout, nav/controls hidden, every floor plan printed full page. 13 pages (`examples/1-Sunset-Proposal-print.pdf`) |
| Fixed 16:9 slides letterboxed on phones; no viewport meta | d1buchu | Responsive down to 390 px with no horizontal overflow (tested); matrix stacks; sticky total dock |
| Horizontal overflow on mobile (397 > 390 px) | DRAFT | Tested at 390 px: scrollWidth 390 |
| Arial only / not the brand | 1sunset | D-One palette + Cormorant Garamond / DM Sans (embedded), eyebrow → title → rule pattern, approved tier copy from `d-one-proposal/references/content.md` |
| Stock hero image | – | Hero backdrop is the client's own drawing, inverted to gold linework |
| Internal pricing leaking risk | – | Client page carries sell prices only; the test fails the build if cost, ÷0.6, Odoo, pricelist or OPEN notes appear in the embedded data |

## Asset issues found in the read-only skill assets (not changed)
- `d-one-proposal/assets/images/audio/mid.jpg` shows a brass light toggle switch, not an audio product → skipped (copy only).
- `cctv/premium.jpg` is a dimensioned spec drawing, not a lifestyle photo → skipped.

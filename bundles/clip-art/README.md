# clip-art bundle

One set of clip art that Groceries and Pantry Dates share: about 430 drawings
of grocery and household items, and the Swift package that searches them and
matches items to them. An app enables it with `bin/sync --bundle clip-art`, as
[bundles](../../docs/releases.md#bundles) describe, and follows the synced
[adopter page](files/docs/clip-art/README.md), which also says how an app uses
the set and how matching works. This page is for whoever changes the set: its
decisions, catalog, and the style guide that every drawing follows so later
additions match. Sync doesn't install it.

## Decisions

Groceries drew the set for itself. The owner decided there on 2026-12-16 that
it has its own set of about 400 drawings, since emoji cover only about 130
foods and Pantry Dates' Lucide icons 58. They are flat and colorful with soft
shading, on a transparent background, and simple enough to read at list-row
size. Claude draws each as SVG code, which needs no image API key. On
2026-12-21 the owner reviewed the pilot in
[jubishop/groceries#28](https://github.com/jubishop/groceries/issues/28) and
chose to continue with Claude, dropping the image API option.

The agent decided on 2026-12-16 that the style guide and catalog are committed
with the set, that a grocery bag is the fallback when nothing fits, and that
every drawing fills the same square canvas.

On 2026-12-22 the owner chose one shared set, since much of what is bought in
Groceries later goes into Pantry Dates: the same food should look the same in
both, and each new drawing should reach both. The agent decided the rest that
day, in
[issue #192](https://github.com/jubishop/project-starter/issues/192):

- **A bundle, not a package of its own repository,** which would need its own
  checks, releases, and updater. Each drawing is a managed file, but the
  [measured cost](#size) is small.
- **Only what an app builds from syncs.** The style guide, `check-clip-art`,
  and `contact-sheet.swift` stay here, where drawings are added: an adopter
  can't change a managed drawing, and its `bin/check` already compares each
  with its hash.
- **Groceries' own code stays there:** `ArtGuesser`, which decides when to
  pick and saves the result, its made-up model for UI tests, photos, and sync.

On 2026-12-23 the set gained 30 drawings of foods that the owner's Pantry
Dates history held and the set lacked, such as dips, nut butters, jerky, dried
fruit, and powders
([issue #193](https://github.com/jubishop/project-starter/issues/193)). Checked
against that history, the picker still failed most names that put a flavor
before a food the catalog lists. Among made-up ones, blueberry scones got
blueberries, and garlic naan nothing. The agent decided to match an item's last
words, which the model only confirms, rather than list each flavor as a synonym.
Of 187 made-up names, many of them brands and flavored foods, that got 153 right
instead of 103, where only rewording the model's instructions got 106. Asked
about popsicles cherry, the model agreed that they are cherries, so it is asked
about popsicles first. Telling it in its instructions that a flavor can come
last made it refuse a sixth of the endings it had rightly confirmed.

## Files

| Path | Contents |
| --- | --- |
| `files/Packages/ClipArt/catalog.json` | The [catalog](#catalog) of drawings. |
| `files/Packages/ClipArt/Drawings/<key>.svg` | Each catalog item's drawing. |
| `files/Packages/ClipArt/bundle-clip-art` | Builds the set into an app; see [in an app](#in-an-app). |
| `files/Packages/ClipArt/Package.swift`, `Sources/` | The ClipArt package. |
| `check-clip-art` | Checks the catalog, and each drawing's canvas and [SVG features](#svg-features). |
| `contact-sheet.swift` | Renders a [contact sheet](#contact-sheet) for review. |
| `tests/` | The bundle's [tests](#tests). |

## Catalog

`catalog.json` gives the set's `revision`; names the `fallback` drawing,
`grocery-bag`; lists the `categories`, each a `key` and a display `name`, in the
order a picker shows them; and lists the `items`, grouped in the categories'
order and sorted by key within each.

The `revision` tells an app when a release brings a newer set, to pick again
from. Two phones can hold different sets, and Groceries has the pick with the
higher revision win on both, so the revision never goes down. `check-clip-art`
has the first change to the catalog after a release raise it by one. Raise it too
when a change to the [matching](files/docs/clip-art/README.md#how-matching-works)
should reach the items that have a drawing. One drawn anew needs no other
revision, since apps store only its key.

Each item has:

- `key`: the name in lowercase kebab case without accents, such as
  `jalapenos` for `Jalapeños`, naming its drawing. Apps store it, and
  Groceries syncs it, so never change or remove one a release has shipped,
  even if the name changes; `check-clip-art` fails if one is gone since the
  latest release.
- `name`: the display name, as a shopping list writes it, in sentence case:
  plural for what is bought several at a time, such as `Apples`, and singular
  otherwise, such as `Milk`.
- `category`: a category's key.
- `expires`: whether an app that tracks expiration dates, such as Pantry
  Dates, offers it: `true` for all food and drink, and for anything else whose
  package usually has an expiration or best-by date, such as vitamins,
  medicine, sunscreen, batteries, baby formula, and pet food.
- `synonyms`: lowercase search terms beyond the name, such as the other
  grammatical number, varieties, and other common names, without brand names.

An app's picker and the on-device model both read the catalog. The model
matches items to drawings by these names and synonyms, so a synonym also
teaches it what a drawing shows.
[Matching](files/docs/clip-art/README.md#how-matching-works) also reads an
item's first and last words, so a synonym such as `soup` covers every kind of
soup. Give a food whose last word means something else its whole name as a
synonym, such as `peanut butter cups`, which aren't cups, or `lemon juice`, since
`juice` alone is orange juice.

## In an app

iOS draws SVGs only from an asset catalog, so `bundle-clip-art` compiles the
drawings into `ClipArt.bundle` in the app, beside `catalog.json`. Adding a
drawing needs no change to an app's project. The bundle holds each drawing's
vectors, which draw at any size, and copies already drawn at 64 points, a
little over a list row's, which keep it near 12 MB; copies at the canvas's own
256 points would take about 80 MB.

## Style guide

### Canvas and subject

- Every drawing is a 256-unit square, `width="256" height="256"
  viewBox="0 0 256 256"`, with a transparent background and no background
  shape.
- Center the item, with its longer side about 190 to 220 units, and keep
  everything, strokes included, inside a 16-unit margin.
- Draw the item as a shopper recognizes it: the food itself when it is sold
  loose, such as apples, and its usual package when it is sold packaged, such
  as milk. Show a few, such as a bunch of bananas, when that reads better.
- Use a front or three-quarter view from slightly above.
- Use no text, letters, numbers, or brand marks.
- Keep it simple: one subject of a few parts, whose details still read at
  list-row size, 40 points, with no line thinner than 3 units.

### Light and shading

- Light comes from the top left.
- Fill each main part with a gradient from its light tone at the top left to
  its dark tone at the bottom right: linear, or radial with its center near
  `cx="0.38" cy="0.3"` for round forms.
- Optionally shade a part's lower right with its deep tone at 25 to 35
  percent opacity, clipped to the part.
- Give the main part one highlight near its top left: white at 40 to 60
  percent opacity, as a short rounded stroke or a small shape.
- Draw no drop shadows, cast shadows, or blur.

### Outlines

- Outline every part in its own hue's deep tone, never black, 5 units wide
  with round joins.
- Draw inner details, such as seams, ridges, and marbling, 3 to 4 units wide
  in the deep tone, often at reduced opacity.

### Color

Use the palette's tones when an item's color matches a hue, and otherwise
build the three tones of its own color the same way. Keep large fills
mid-tone or lighter, so the item reads on the dark list background, and
outline white items in the white hue's gray deep tone, so they read on the
light one.

| Hue | Light | Dark | Deep | Used for |
| --- | --- | --- | --- | --- |
| Red | `#F26B5B` | `#C9302C` | `#9E2420` | Apples, tomatoes |
| Orange | `#FFAE45` | `#E5700F` | `#A84F08` | Carrots, juice |
| Yellow | `#FFE27A` | `#F2B825` | `#B9820F` | Bananas, cheese |
| Leaf green | `#8FD16A` | `#4E9F38` | `#3B7A2A` | Leaves, peas |
| Deep green | `#6DBA55` | `#2E6F2C` | `#22521F` | Broccoli |
| Pink | `#FFC4D8` | `#EE7FA6` | `#B0466F` | Ice cream |
| Salmon | `#FFB08A` | `#F07A50` | `#A8442B` | Fish |
| Meat red | `#E8645C` | `#B83A35` | `#6E1F1C` | Red meat |
| Crust | `#E7AE6C` | `#B56E32` | `#7A4520` | Bread |
| Wheat | `#FCE3A6` | `#EDBE62` | `#B07F30` | Pasta, dough |
| Kraft | `#E3BF92` | `#B98A58` | `#7A5530` | Paper bags |
| Blue | `#9AD3F7` | `#3D9BE9` | `#185A9A` | Packaging, frozen goods |
| White | `#FFFFFF` | `#D6DCE2` | `#8E9AA6` | Cartons, paper |
| Metal | `#E6EAEE` | `#95A1AC` | `#67727D` | Cans, trays |

### SVG features

iOS draws SVGs with CoreSVG, which supports only part of SVG, so drawings use
only the `svg`, `defs`, `g`, `path`, `circle`, `ellipse`, `rect`, `line`,
`polyline`, `polygon`, `linearGradient`, `radialGradient`, `stop`,
`clipPath`, and `use` elements, with presentation attributes rather than CSS.
They hold no text, images, filters, masks, or references outside their own
file. `check-clip-art` enforces these and the canvas.

## Adding a drawing

1. See whether an existing drawing fits with another synonym, and if so, add
   only that.
2. Add the item to `catalog.json`, in its category by key, with whether it
   expires.
3. Draw `files/Packages/ClipArt/Drawings/<key>.svg` by the style guide.
4. Run `bundles/clip-art/check-clip-art`, which says when the catalog needs a
   higher `revision`.
5. Render the new drawing beside a few existing ones on a contact sheet,
   fix any placement it reports, and check that the drawing matches them and
   reads on both backgrounds.
6. Finish with a [release](../../docs/releases.md#cut-a-release), whose manual
   follow-up has each adopter that enables the bundle take the sync as
   [production code](../../docs/releases.md#production-files-in-bundles).

## Contact sheet

On a Mac, `swift bundles/clip-art/contact-sheet.swift` renders the whole set,
or the drawings whose keys follow it, into one PNG: each drawing large on a
white card with its name and key, then at list-row size on light and dark list
backgrounds. AppKit draws the SVGs through CoreSVG, as an app will, so the
sheet shows what an app draws. `--compact` draws each drawing smaller with only
its name, 14 to a row, to fit the whole set in one image. `--columns` sets the
columns, `--title` the title, and `--output` the file,
`.cache/clip-art-contact-sheet.png` by default, which Git ignores. The script
then names each drawing that paints outside the 16-unit margin or more than 4
units off the canvas's center, and exits 1 if any does.

## Size

The bundle's 436 files hold 1.0 MB. On 2026-12-22, when it had 406, enabling it
in disposable clones of the two apps on an M-series Mac changed no time an
adopter would notice, so the set stays a bundle:

| Measure | Before | After |
| --- | --- | --- |
| A sync's dry run of Pantry Dates | 0.6 s | 0.6 s |
| Pantry Dates' `bin/check` | 0.24 s | 0.26 s |
| Pantry Dates' `.project-starter.json` | 2 KB | 68 KB |
| Groceries' `.project-starter.json` | 11 KB | 77 KB |
| Pantry Dates' packed Git history | 0.7 MB | 1.1 MB |

The manifest holds each drawing's hash and its place under `production`, so
adding a drawing changes two of its lines. Read an app's settings from it with
a JSON tool rather than whole. The first sync also prints every path twice, 33
KB; later ones name only what changed.

## Tests

`tests/test_clip_art.py` checks the set with `check-clip-art`, that the check
finds what would break an app, how `bundle-clip-art` builds a set with a fake
`actool`, and that the bundle syncs into an adopter as production code. On the
Mac, it also compiles the real set with Xcode's `actool`, in about 4 seconds.
`tests/ClipArtTests` holds the package's Swift tests, which
[`test-swift`](../../docs/validation.md#swift-package-tests) runs in the
Simulator, with a fake model. That an app loads each drawing shows only once it
is built, so each adopter's hosted test checks that.

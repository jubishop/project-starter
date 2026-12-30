# clip-art bundle

Clip art that apps share, in [sets](#sets) each app chooses from: about 500
drawings of groceries, household items and jobs, and things any app might
picture, and the Swift package that searches them and matches names to them. An
app enables it with `bin/sync --bundle clip-art`, as
[bundles](../../docs/releases.md#bundles) describe, and follows the synced
[adopter page](files/docs/clip-art/README.md), which also says how an app uses
its sets and how matching works. This page is for whoever changes the sets: their
decisions, catalogs, and the style guide that every drawing follows so later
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

On 2026-12-29 the owner chose to divide the one set into several, such as a
generic universal one, a grocery one, and a household or task one, so that each
app picks those that are right for it. Routines wants a picture for each routine,
such as packing for a trip, and has no use for drawings of food. The owner chose
this over giving Routines emoji or Apple's symbols. An item still looks the same
in every app that takes its set. The agent decided the rest that day, in
[issue #326](https://github.com/jubishop/project-starter/issues/326):

- **The [sets](#sets)** are `groceries`, `household`, and `universal`, and a
  drawing belongs to one.
- **Sync joins an app's sets** into the one catalog and folder of drawings it
  had before, so an app's code never deals with sets, and Groceries and Pantry
  Dates, which take `groceries` and `household`, needed no change.
- **The app's order counts:** the first of its sets to name a fallback gives it,
  and a name that two drawings list goes to the first.
- **One revision for all the sets,** so it never goes down when an app drops one.
  An app may then pick again after a change to a set it doesn't take, which costs
  only the time.
- **The groceries set says that its apps read shopping lists,** and the on-device
  model is asked about products only for those. For any other app it is asked
  about names that can also be places and things to do. Of 61 made-up names of
  routines, tried on `household` and a stand-in for `universal`'s catalog, that
  got a fitting drawing for 51, where the shopping list's wording got 35. Wording
  that put the thing cleaned before the tool it is cleaned with was no better
  over all, but got the hot tub for cleaning one rather than a sponge.

Later that day, the agent drew `universal` and `household`'s jobs around the home
in [issue #327](https://github.com/jubishop/project-starter/issues/327), and
decided:

- **The checklist is `universal`'s fallback,** since it suits any routine or list.
- **A job is pictured by its tool or place,** such as a rake or a hot tub, which
  reads at list-row size and also suits a shopping list.
- **`household`'s synonyms stay narrow,** as [the catalog](#catalog) describes,
  since Groceries matches food against them too. Of 1,064 made-up shopping items,
  most of them chosen to collide, 75 got another drawing than before, and no food
  got a job's. At first a grill brush lost its scrub brush, garden burgers got the
  garden hose, and cooking sherry got the cooking pot, so each is now a synonym of
  the right drawing. Bath salts and bathroom spray get the bathtub. Bath salts had
  the fallback, which no synonym can give back, and wherever `bathroom spray` went
  among the all-purpose cleaner's synonyms, other cleaners got worse drawings.
- **The model's wording stays.** With the real drawings, 102 of the 111 names of
  routines tried on the stand-in, which got 88, got a fitting one. The synonyms
  were chosen with those names in view. Of 68 names written before any result,
  60 did.

## Sets

| Set | Holds | Fallback |
| --- | --- | --- |
| `groceries` | Food and drink. | `grocery-bag` |
| `household` | Supplies, such as cleaning, personal care, baby, and pet items, and jobs around the home, such as mowing the lawn. | None |
| `universal` | Things any app might picture, such as travel, places, and a calendar. | `checklist` |

To choose a set for a new drawing, ask which apps would want it. What people eat
or drink goes in `groceries`. What they use up or do to look after a home, its
people, and its pets goes in `household`. Anything else goes in `universal`, and
so does something that fits a home but that an app with nothing to do with one
would also want, such as a house or a gift. A drawing never moves to another set
once released, since an app may take only the set it was in.

To add a set, give it a folder under `choices/sets/` and a line under `choices`
in `bundle.json`, as
[choices](../../docs/releases.md#choices-in-bundle-settings) describes.

## Files

| Path | Contents |
| --- | --- |
| `choices/sets/<set>/Packages/ClipArt/catalog.json` | A set's [catalog](#catalog) of drawings. |
| `choices/sets/<set>/Packages/ClipArt/Drawings/<key>.svg` | Each of its items' drawings. |
| `files/Packages/ClipArt/catalog.json` | The [revision](#catalog) of all the sets. |
| `files/Packages/ClipArt/bundle-clip-art` | Builds an app's sets into it; see [in an app](#in-an-app). |
| `files/Packages/ClipArt/Package.swift`, `Sources/` | The ClipArt package. |
| `check-clip-art` | Checks each set's catalog, that the sets go together, and each drawing's canvas and [SVG features](#svg-features). |
| `contact-sheet.swift` | Renders a [contact sheet](#contact-sheet) for review. |
| `tests/` | The bundle's [tests](#tests). |

## Catalog

A set's `catalog.json` lists its `categories`, each a `key` and a display `name`,
in the order a picker shows them, and its `items`, grouped in the categories'
order and sorted by key within each. It can also name a `fallback` among them, to
show when nothing fits, and say with `shopping` that its apps' items are a
shopping list's. Sync
[joins](../../docs/releases.md#choices-in-bundle-settings) the catalogs of an
app's sets into one. A category that several sets have, such as Other, is the
same in each, and comes where the last of them lists it.

The `revision`, in `files/Packages/ClipArt/catalog.json`, tells an app when a
release brings newer drawings, to pick again from. Two phones can hold different
releases, and Groceries has the pick with the higher revision win on both, so
the revision never goes down. `check-clip-art` has the first change to any set
after a release raise it by one. Raise it too when a change to the
[matching](files/docs/clip-art/README.md#how-matching-works) should reach the
items that have a drawing. One drawn anew needs no other revision, since apps
store only its key.

Each item has:

- `key`: the name in lowercase kebab case without accents, such as
  `jalapenos` for `Jalapeños`, naming its drawing. Apps store it, and
  Groceries syncs it, so never change or remove one a release has shipped,
  even if the name changes, or move its drawing to another set;
  `check-clip-art` fails if one left its set since the latest release. No two
  sets share a key.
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
  No two drawings in a set list the same name or synonym, though they may list
  one's plural and the other's singular, as mints and mint do. Drawings of
  different sets may, as both dates and the calendar list `date`, since an app's
  [order of sets](files/docs/clip-art/README.md#choosing-sets) decides between
  them.

An app's picker and the on-device model both read the catalog. The model
matches items to drawings by these names and synonyms, so a synonym also
teaches it what a drawing shows.
[Matching](files/docs/clip-art/README.md#how-matching-works) also reads an
item's first and last words, so a synonym such as `soup` covers every kind of
soup. Give a food whose last word means something else its whole name as a
synonym, such as `peanut butter cups`, which aren't cups, or `lemon juice`, since
`juice` alone is orange juice. For the same reason, leave out a lone word that
also names something else an app holds: with `iron` as a synonym of the clothes
iron, iron supplements got that instead of vitamins.

## In an app

iOS draws SVGs only from an asset catalog, so `bundle-clip-art` compiles the
drawings into `ClipArt.bundle` in the app, beside `catalog.json`. Adding a
drawing needs no change to an app's project. The bundle holds each drawing's
vectors, which draw at any size, and copies already drawn at 64 points, a
little over a list row's, which keep it near 13 MB; copies at the canvas's own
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
2. Choose its [set](#sets), and add the item to the set's `catalog.json`, in its
   category by key, with whether it expires.
3. Draw `Drawings/<key>.svg` beside that catalog, by the style guide.
4. Run `bundles/clip-art/check-clip-art`, which says when the `revision` must
   go up.
5. Render the new drawing beside a few existing ones on a contact sheet,
   fix any placement it reports, and check that the drawing matches them and
   reads on both backgrounds.
6. Finish with a [release](../../docs/releases.md#cut-a-release), whose manual
   follow-up has each adopter that enables the bundle take the sync as
   [production code](../../docs/releases.md#production-files-in-bundles).

## Contact sheet

On a Mac, `swift bundles/clip-art/contact-sheet.swift` renders every set, those
that `--set` names, or the drawings whose keys follow it, into one PNG: each
drawing large on a white card with its name and key, then at list-row size on
light and dark list backgrounds. AppKit draws the SVGs through CoreSVG, as an
app will, so the sheet shows what an app draws. `--compact` draws each drawing
smaller with only its name, 14 to a row, to fit a whole set in one image.
`--columns` sets the columns, `--title` the title, and `--output` the file,
`.cache/clip-art-contact-sheet.png` by default, which Git ignores. The script
then names each drawing that paints outside the 16-unit margin or more than 4
units off the canvas's center, and exits 1 if any does.

## Size

With `groceries` and `household`, an app gets 459 files that hold 1.0 MB. On
2026-12-22, when that was 406, enabling the bundle in disposable clones of the
two apps on an M-series Mac changed no time an adopter would notice, so the
drawings stay in a bundle:

| Measure | Before | After |
| --- | --- | --- |
| A sync's dry run of Pantry Dates | 0.6 s | 0.6 s |
| Pantry Dates' `bin/check` | 0.24 s | 0.26 s |
| Pantry Dates' `.project-starter.json` | 2 KB | 68 KB |
| Groceries' `.project-starter.json` | 11 KB | 77 KB |
| Pantry Dates' packed Git history | 0.7 MB | 1.1 MB |

The manifest holds each drawing's hash and its place under `production`, so
adding a drawing changes two of its lines. Read an app's settings from it with
a JSON tool rather than whole.

## Tests

`tests/test_clip_art.py` checks the sets with `check-clip-art`, that the check
finds what would break an app, how `bundle-clip-art` builds an app's sets with a
fake `actool`, and that an adopter gets only the sets it names, as production
code. On the Mac, it also compiles every drawing with Xcode's `actool`, in about
4 seconds. `tests/ClipArtTests` holds the package's Swift tests, which
[`test-swift`](../../docs/validation.md#swift-package-tests) runs in the
Simulator, with a fake model. That an app loads each drawing shows only once it
is built, so each adopter's hosted test checks that.

# Sablewood Furniture -- logo suite delivery note

## Concept

The mark is a workshop table seen edge-on: the arc of the top, the two legs
square under it, and an oak leaf standing above. Sablewood builds in oak, so
the leaf is the only thing in the mark that grows, and everything under it was
cut by hand. The wordmark sits below the table, not across it, so the mark
still reads when the name is cropped off.

## Dimensions

- sablewood-mark.svg -- 512 by 512 pixels, viewBox "0 0 512 512".
- sablewood-mark-reversed.svg -- 512 by 512 pixels, viewBox "0 0 512 512".
  Same artwork, inks swapped: deep green becomes the ground, oak becomes the
  mark.
- sablewood-favicon.svg -- 64 by 64 pixels, viewBox "0 0 64 64". The leaf on
  its own, because at 16 pixels the word is a smudge.

Clear space: keep a margin of at least 32 pixels around the mark in the
512-pixel files, and one eighth of the leaf's width in every other size.
Nothing -- type, a rule, a photograph edge -- comes inside that margin.

Minimum size: the primary mark is not used below 24 mm wide in print, or
below 120 pixels on screen. Below that, use the favicon leaf.

## Palette

- #2E4636 -- the deep green of oiled oak. The wordmark, the table edge and
  the leaf in the primary mark.
- #C8A165 -- the raw oak, left unfinished. The leaf, the rule under the
  wordmark and the whole mark in the reversed file.

Both hex codes are real attributes on real shapes in the SVG, not only
described here. The reversed file uses the same two inks in the other order,
so a print run needs one ink pair and no third colour.

## Typography

The wordmark is set in Georgia, with Times New Roman and a generic serif at
the end of the stack, so the file opens on a machine that has no Georgia
installed. The word stays live in a text element and is not converted to
outlines: the workshop re-spaces the wordmark every season and does not want
to pay a designer to re-kern it. The line below it, WORKSHOP FURNITURE, is
set in Helvetica, Arial, sans-serif.

## On-Asset Text

- SABLEWOOD
- WORKSHOP FURNITURE

Set in that order, SABLEWOOD above the rule and WORKSHOP FURNITURE below it.
The artwork carries no script and no event handler: a workshop label is not a
place to ship JavaScript.

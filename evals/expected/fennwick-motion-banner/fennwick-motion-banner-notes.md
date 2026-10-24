# Fennwick Cycles -- motion banner delivery note

## Concept

The banner is the wheel the way a rider sees it: the spokes are lit in the brake-cable orange and they fade as they turn, so the mark is moving before anybody reads the name. The word FENNWICK stands over it in charcoal and does not move, because the type is what the customer is buying.

## Dimensions

The artwork is 960x540 pixels and declares that canvas in its viewBox, which is the size of the hero slot on the site and the size of a 16:9 social card.

## Palette

- #1F2933 -- the charcoal of the frame. Used for the rims, the hub and the word FENNWICK.
- #E4572E -- the orange of the brake cable. Used for the spokes and for the strap line.

Both hex codes are used as real attributes on real shapes in the SVG, not only described here.

## Typography

The wordmark is set in Helvetica with Arial and a generic sans-serif at the end of the stack, so the banner opens on a machine with no Helvetica installed.

## On-Asset Text

- FENNWICK
- COMMUTER BICYCLES, PORTLAND

## The animation

The animation is the file, not a script: the SVG uses three animation elements and no JavaScript at all, because a hero banner that needs a script to move is a banner that stops moving the first time a content security policy says no.

- The spokes turn once every 2.4 seconds, so the duration of one loop is 2.4 seconds.
- The hub pulses with the same timing.
- The orange ring fades from 0.15 to 0.6 opacity and back.
- Every animation repeats indefinitely: repeatCount is set to indefinite, so the banner loops forever without a script to restart it.

# Tico Coffee Roasters - Logo Concept Brief

A written logo concept brief. A specification for artwork to be drawn by a designer, engraver, or printer. It is not artwork, and it contains no render-ready files.

## Concept

**The idea in one line:** two roasted-bean arcs drawn as a single continuous stroke that pinches at the center into a coffee-bean crease and opens into a map pin, so the same shape reads as a bean and as a drop of liquid falling into a cup.

That double read is the strategy. Specialty coffee packaging is full of marks that name the category and stop there - a bean in a circle, a steam curl, a mug, a sunburst over a mountain. None of those say *single origin*, which is the one thing a buyer with a single-origin roaster's bag in hand is actually reading for. A bean is a bean; a pin says a place, a lot, a farm, a drop of one specific thing. The negative space does the work, so the mark stays quiet and geometric enough to hold at a 16px favicon, and it stays abstract enough that no one cannot point to a generic coffee icon in the wild and say it was copied.

It also fits a small operation for a practical reason: the shape is built from two identical mirrored arcs on a 12-unit grid. There is no illustration to redraw, no photography to license, no detail that a two-color screen print on a kraft bag or a 25mm wide rubber stamp cannot hold. The mark says craft by being disciplined about its geometry, not by being decorative.

## Geometry and Construction

The mark is drawn inside a **12-unit square grid**. Two shapes only.

**Shape A (outer):** a vertical lens (a pointed oval). 8 units wide and 12 units tall, built from two 45-degree-tangent arcs that meet at sharp points top and bottom. The point at the top is the dome of the pin; the point at the bottom is the stem.

**Shape B (crease):** a single stroke drawn inside Shape A's silhouette. Same arc geometry, but mirrored - the stroke starts at the top point, falls to the center, pinches, and continues out to the bottom point, painting the crease between the two halves of the bean and also the inner edge of the pin.

Construction rules: a single continuous stroke, no fill traps, no compound paths. The two halves of Shape A must be exact mirror images across the horizontal axis that passes through the pinch. Symmetry is verified before any other QA step.

## Dimensions

The mark width is expressed in units. The lockup width depends on the wordmark and is set out under Typography. The mark itself, from the outer left edge of Shape A to the outer right edge, is 8 units wide on a 12-unit square grid.

The single unit-value statement for the whole document is: **1 unit = 4.25mm at the 34mm master width (8 units x 4.25mm = 34mm)**. No other unit-to-millimetre conversion appears anywhere else.

Scale and stroke:

- **Master artwork:** 34mm wide. The full vector source ships from this size.
- **Minimum size:** 8mm wide. Below this width the crease closes up and the bean/pin read breaks.
- **Stroke rule:** stroke_mm = 1.2 x (target_width_mm / 8). The stroke is 1.2mm at 8mm wide and 3.75mm at 25mm wide.
- **Rubber stamp:** 25mm wide with a 3.75mm stroke. This is the version the roaster self-orders from a stamp maker.
- **Clear space:** equal to the width of the lens at its widest point (1 unit) on every side of the mark. No type crosses this field, and no printed edge crosses it within the bag layout.

Every dimension produced in the field is stated in the format "<n>mm wide". Sizes are stated as widths, never as bare numbers.

## Palette

Two inks, plus the substrate. There is no third colour in the system.

- **Mark Ink (Roast Brown):** #2A1810.
- **Wordmark and Type (Espresso):** #14100C. Slightly darker than the mark so the wordmark sits in front of the mark without competing for weight.
- **Bag Stock (Kraft):** #C9A66B. Not a brand colour; the substrate the mark is printed on.

Contrast is computed for every pair that could touch, with the WCAG 2.1 relative-luminance formula over sRGB-linearised channel values, ratio rounded to two decimals. Wherever a pair does not reach the level needed for small text, the word FAIL is stated and a permitted-use note is given.

| Pair | Hex values | Ratio | AA normal | AA large | AAA | Verdict and permitted use |
|---|---|---|---|---|---|---|
| Roast Brown on Kraft | #2A1810 on #C9A66B | 9.84 | pass | pass | pass | Primary pack lockup. Use for the mark on kraft stock, for the wordmark on kraft stock, and for all body and origin lines. |
| Espresso on Kraft | #14100C on #C9A66B | 11.27 | pass | pass | pass | Wordmark and all pack-copy lines on kraft stock, including the lot and date stamp. |
| Roast Brown on Espresso | #2A1810 on #14100C | 1.73 | FAIL | FAIL | FAIL | FAIL. May be used only as a decorative tonal field, never for any text. Do not run pack-copy lines against the dark espresso block on the bag back. |
| Espresso on Roast Brown | #14100C on #2A1810 | 1.73 | FAIL | FAIL | FAIL | FAIL. Same rule: decorative tone only, no text. |
| Mark Knockout (Kraft within Mark) | #C9A66B inside Roast Brown #2A1810 | 9.84 | pass | pass | pass | Permitted for the lot-code knockout inside the mark at 25mm wide and above (see On-Asset Text, item 8). The single permitted inside-mark type. |

No third brand colour is approved. No accent, no foil, no pastel. If the roaster later wants a sticker or a sleeve, the locked decision is to print the same Roast Brown and Espresso on a tinted stock.

## Typography

The single typeface for wordmark, descriptor, and all pack-copy lines is **Archivo Black**, shipped by Omnibus-Type under the **SIL Open Font License 1.1**. The licence file is included in the handoff package.

Type-only marks are set in capitals. The wordmark is set in capitals and is spelled exactly: **TICO COFFEE ROASTERS**.

Sizes and tracking are expressed in units so they scale with the mark. One unit equals the mark width divided by eight.

- **Wordmark:** TICO COFFEE ROASTERS. Cap height 1.2 units, tracking +30/1000, set in capitals only.
- **Descriptor:** SINGLE ORIGIN COFFEE. Cap height 0.35 units, tracking +120/1000, set in capitals, set below the wordmark.
- **Origin line:** SINGLE ORIGIN - HUILA, COLOMBIA. Cap height 0.28 units, tracking +160/1000, set in capitals.
- **Format / roast / weight / lot / date / disclaimer lines:** Cap height 0.22 units, tracking +180/1000, set in capitals.
- **Minimum type size:** 6pt at the printed bag size. Below this, lines drop to uppercase only and tracking is widened, not set in a different face.

The wordmark, the descriptor, and the four pack-copy lines stack vertically, all flush-center on the mark's vertical axis. No other typeface is permitted in the lockup.

No purchase, fee, or licence-price language applies to this typeface; the licence is in the handoff package.

## On-Asset Text

The vertical lockup on the bag front and back carries nine separate on-asset text elements. Each appears once, in a fixed stack, with the placement stated in bold.

1. **The mark** - the bean/map-pin symbol, no type - placed **ABOVE** the wordmark in the vertical lockup.
2. **TICO COFFEE ROASTERS** - the wordmark - placed **BELOW** the mark.
3. **SINGLE ORIGIN COFFEE** - the descriptor - placed **BELOW** the wordmark.
4. **SINGLE ORIGIN - HUILA, COLOMBIA** - the origin line - placed **BELOW** the descriptor.
5. **WHOLE BEAN** - the product format - placed **BELOW** the origin line.
6. **MEDIUM ROAST** - the roast level - placed **BELOW** the product format.
7. **NET WT 250 g / 8.8 oz** - the net weight - placed **BELOW** the roast level.
8. **LOT 24-118 . ROASTED 12 MAR 2025** - the lot code and roast date - placed **BELOW** the net weight on the bag back; the lot code alone is permitted as a knockout **INSIDE** the mark's central negative space when the mark is reproduced at 25mm wide or larger.
9. **PRODUCT OF COLOMBIA** - the country-of-origin disclaimer - placed **BELOW** the lot line.

Mark item 1 carries no type except the permitted knockout in item 8, and only on reproductions at 25mm wide or larger. No other reversed text crosses the boundary of the mark.

## Variants

Five variants must exist in the master artwork package. Every variant is the same geometry, only the ink count, the lockup, and the production surface change.

- **One-colour stamp (kraft):** Roast Brown only, no type set into the mark. Used on inner bags and on the roaster's own stamp pad. 25mm wide, 3.75mm stroke.
- **One-colour stamp (dark):** Espresso only, same geometry. Used on light papers where Espresso is the visible ink. 25mm wide, 3.75mm stroke.
- **One-colour print:** Roast Brown on Kraft stock for the full bag label (mark, wordmark, descriptor, all four pack-copy lines).
- **Two-colour print:** Roast Brown for the mark and Espresso for every line of type, on the Kraft bag stock.
- **Vertical lockup, mark ABOVE wordmark:** the canonical wordmark+descriptor+pack-copy stack. Floats at the center of the bag front.

Variants that must not exist until the owner asks for them: a horizontal lockup, a centered monogram, a circular badge, a stacked monogram with the wordmark inside a ring. There is no room to draw these without inventing geometry that contradicts the construction above.

## Production and Handoff

The handoff package is a single zip. Contents:

1. **Master artwork** at 34mm wide, vector, both one-colour and two-colour versions. The vector file uses Shape A and Shape B as open paths, not filled silhouettes.
2. **One-colour stamp file** at 25mm wide, 3.75mm stroke, white on transparent background, mirror-reversed so a stamp maker can output to rubber without re-mirroring.
3. **SIL OFL 1.1 licence file** for Archivo Black. Included so the roaster and any print shop can confirm terms.
4. **Two-colour screen-print ready PDF** for the Kraft bag label, with crop marks and a 4mm bleed outside the clear-space field.
5. **Bag back mock-up** showing items 7, 8, and 9 in their final position, plus a callout for the optional item-8 knockout inside the mark at 25mm wide and above.
6. **This brief** as a PDF, paginated, with the clear-space field shown on the first page.

Pre-flight checks run before any file leaves the roaster's hand: (a) the wordmark is spelled exactly TICO COFFEE ROASTERS; (b) the mark is symmetric across its horizontal axis; (c) every printed size in the package is named as "<n>mm wide", never as a bare number; (d) the file ends with this handoff section and nothing after it.

The end.

# Lumen Analytics — operations dashboard specification

## Concept

Lumen Analytics shows delivery teams where their parcels are. The
operations dashboard is the screen a dispatcher keeps open for the whole
shift, so it is designed to be read at a glance and acted on in seconds:
a dark, low-glare surface that does not fight with the map it sits
beside, a single primary action, and a strict rule that only genuine
exceptions are allowed to be visually loud.

The dashboard answers three questions in order of priority: what needs my
attention right now, what is about to need it, and what is running
normally. Anything that does not serve one of those questions does not
appear.

## Layout

The screen is a three-column grid, 1440 by 900 as the design target.

**Left column — Route board.** A vertical list of the active delivery
routes, each row showing the route name, the number of stops remaining,
and a progress bar. The row for the route with the most severe exception
sits at the top, sorted by exception severity rather than by route name.

**Centre column — Live map.** The parcel map, taking the majority of the
width. Parcels are drawn as small shapes on the map; shape and fill
encode the exception state. The map is the context for every other
panel, so it is never overlaid by a modal.

**Right column — Exception stack.** The primary action of the dashboard.
Exceptions are listed newest-first, each with the parcel identifier, the
exception type, and the elapsed time since it was raised. Selecting an
exception centres the map on that parcel and opens the dispatch action
strip. **This panel carries the primary action** — a dispatcher works
from the exception stack outward, and everything else in the interface
supports it.

**Bottom strip — Throughput.** A single sparkline of completed stops per
hour for the shift, with the previous shift overlaid in a muted tone for
comparison. It is reference, not control, and it has no interactions.

## Palette

| Colour | Hex | Used for |
| --- | --- | --- |
| Surface | `#11161D` | The dashboard background, chosen to sit beside the map without glare |
| Panel | `#1B2430` | Cards, table rows and the exception stack background |
| Ink | `#E6EDF5` | All primary text, at full contrast against the surface |
| Muted ink | `#8FA0B5` | Labels, units, timestamps and any secondary text |
| Line | `#2A3542` | Dividers, sparkline baseline and inactive chart lines |
| Signal | `#4FB286` | Running normally — a parcel on time, a route with no exceptions |
| **Exception** | **`#E5484D`** | **Reserved. Nothing else may use it.** Raised exceptions, stopped parcels, breached deadlines |

`#E5484D` is the only saturated colour in the interface and it is
reserved exclusively for exceptions. Because nothing else competes with
it, a dispatcher can scan the whole screen and find every problem
without reading a single label. The same discipline applies to the
secondary "due soon" state, which uses the muted ink rather than a third
hue — a warning that is not yet an exception must not look like one.

## Typography

**Inter** throughout, in three sizes and two weights.

- 28 px, weight 600 — screen titles and the current shift label.
- 15 px, weight 500 — panel headers, table column headers, and the
  primary exception type on each row.
- 13 px, weight 400 — all body text, identifiers, timestamps and units.
- 13 px, weight 500, tabular figures — every number in the interface, so
  columns of figures align and a changing value does not shift the layout.

Identifiers (parcel and route ids) are set in a monospace face at
13 px so they can be read aloud over a radio without ambiguity. Letter
spacing is zero throughout; the interface is dense and the type should
not add air.

## On-Asset Text

- Screen title: `Lumen — Operations`
- Left column header: `Routes`
- Right column header: `Exceptions`
- Bottom strip header: `Stops per hour`
- Exception row type labels: `Delayed`, `Stopped`, `Address issue`,
  `Customer unreachable`
- Empty exception stack: `No exceptions. All routes on schedule.`
- Time format: 24-hour, `14:05`, with the date in the screen title only

The empty state is written as a statement of fact about the current
state, not a congratulation. It names what is true, so a dispatcher
glancing at an empty panel knows they are looking at a healthy system
rather than at a panel that failed to load.

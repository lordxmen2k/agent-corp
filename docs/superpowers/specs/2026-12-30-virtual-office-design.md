# Virtual 3D office — sub-project 1, the office shell — design

Date: 2026-12-30
Author: Gerald Enrique Nelson Mc Kenzie (lordxmen2k@gmail.com)
Copyright: Tico Internet LLC
Status: approved by the operator on 2026-12-30 ("Approved, write the spec")

## 1. The whole ask, and where this document stops

> "when I click on company I want you to add an option called \"Office\" as the
> first option to the left of \"Log\" and make it the default option loaded, it
> should be a virtual 3d office where I can click a directional arrow (forward or
> backward) to sequentially go through and interact with my agents, once one
> shows up I can type a message or send him a voice message (which is converted
> to text) for them to understand what I am trying to accomplish or bounce ideas
> for a project. We also need an option to call for a meeting within the
> directional toggles that would allow me to select participants and even
> instantiate a new job after having a discussion with the agents I choose to
> participate in the meeting (add an all option also so its easier to add
> everybody)"

The ask is five independent sub-projects. Each gets its own spec, plan, build,
test and deploy cycle. This document covers **sub-project 1 only: the office
shell**. It ships the room, the avatars, the walk and the focused-agent card,
and no input of any kind.

| # | Sub-project | This document |
|---|---|---|
| 1 | Office shell — room, avatars, directional walk, default tab | **yes** |
| 2 | Agent conversation — text chat with the focused agent | no |
| 3 | Live mid-job interaction — the existing `kind=question` path | no |
| 4 | Meeting — call, select participants (with "All"), discuss, instantiate a job | no |
| 5 | Voice — voice message to text through MiniMax ASR | no |

## 2. What was decided before this design

* **Order.** The operator chose shell, then conversation, then mid-job
  interaction, then meeting, then voice. Voice is last because it depends on an
  external API whose model id the repository currently gets wrong
  (`control-plane/app/catalog.py:288` lists `speech-2.8-asr`; the live spec's
  enum is `asr-1.0` only), so it must not block what was actually asked for.
* **Placement.** The operator chose: the office renders in the main content
  area of the Office tab, with HTML side panels around or over it. It is
  created the first time the tab opens, then kept mounted, and rendering is
  paused while it is hidden, so switching tabs never reloads the scene.
* **Movement.** The operator chose: the avatar moves and the camera follows,
  because in an office position means something — you walk up to a desk.
* **Chat architecture.** Office chat is a fresh control-plane-side session
  using the bot's system prompt and model chain, not the live mid-job agent.
  `auto_brief.py` is the precedent for the control plane calling
  `/chat/completions` directly. That is sub-project 2's problem, not this one.
* **Mid-job interaction** reuses the existing
  `POST /api/v2/threads/{id}/changes` with `kind: "question"`, which already
  works on a running job. Only a UI is missing. Sub-project 3.
* **Stack, revised twice.** An earlier recommendation of Three.js + React Three
  Fiber + drei + Zustand was withdrawn: the dashboard pins `react@^18.3.1` and
  R3F v9 requires React 19, and for a scene of capsules, boxes and one
  orthographic camera the reconciler buys nothing. The stack is now plain
  `three` and nothing else. See section 4.

## 3. What the live product actually sends

Verified against `http://192.168.68.69:8080` on 2026-12-30.

`GET /api/companies/178ad5f5cb64/agents` returns a **record keyed by slot id**
with 33 entries. The value's `role` field repeats across slots:

```json
{ "QC":         { "role": "QC",       "last_action": "waiting", "last_active_at": 1798557032.3, "current_task_id": "9e4506f1-…" },
  "QC-1":       { "role": "QC",       "last_action": "idle",    "last_active_at": 0.0,          "current_task_id": null },
  "Designer-2": { "role": "Designer", "last_action": "idle",    "last_active_at": 0.0,          "current_task_id": null } }
```

Two consequences bind this design:

1. **Slot ids are the only unique identity, and they live in the record keys.**
   `CompanyAgent` (`dashboard/src/lib/api.ts:56`) has no slot id, and
   `CompanyView` reads the payload with a raw `fetch` and then calls
   `Object.values(agents)`, which discards the keys. The office must work from
   `Object.entries`.
2. **`TeamView` has a live duplicate-key defect.**
   `dashboard/src/v2/views/CompanyView.tsx:331` renders `key={a.role}`, so
   `Designer`, `Designer-1` and `Designer-2` collide. Fixing it is in scope:
   the office needs the same identity and would otherwise inherit the bug.

`last_action` values observed live: `idle`, `waiting`, `talking`. The mapping
in section 6.5 must tolerate values it has not seen.

## 4. Stack and dependencies

Add `three` and `@types/three` to `dashboard/package.json`. Nothing else.

No React Three Fiber, no drei, no Zustand, no physics, no navmesh, no asset
pipeline. The scene is an imperative three.js graph built by a pure module and
wrapped by a thin React component. Focus state is a small external store read
through `useSyncExternalStore`, which keeps React out of the render loop
without a dependency.

Why this and not R3F, stated plainly: the dashboard pins React 18.3.1, so R3F
means either v8 or a React upgrade; the scene is simple enough that declarative
composition earns nothing; and, decisively, a plain three.js scene graph
constructs in Node without WebGL, so geometry and layout are unit-testable
under the same `node --test` harness as the rest of the dashboard. An R3F
`<Canvas>` cannot be rendered by `renderToStaticMarkup`.

## 5. The room

World units are three.js units, y is up, the floor is the xz-plane, and the
room is centred on the origin.

### 5.1 Shape

Desks line all four walls, facing inward. The meeting table sits in the middle
of the open floor. The operator walks the ring between the desks and the table,
so position means something: departments are literal stretches of wall, because
the roster is sorted by role family and placed in order around the perimeter.

```
        ┌──── long side, 9 desks ────┐
   ┌────┴───────────────────────────┴────┐
   │ ▭  ▭  ▭  ▭  ▭  ▭  ▭  ▭  ▭          │
   │                                      │
 s │           ┌──────────────┐           │ s
 h │           │   meeting    │           │ h
 o │           │    table     │           │ o
 r │           │   (inert)    │           │ r
 t │           └──────────────┘           │ t
   │                                      │
   │ ▭  ▭  ▭  ▭  ▭  ▭  ▭  ▭  ▭          │
   └──────────────────────────────────────┘
        └──── long side, 9 desks ────┘
```

Along the inward axis from a wall the order is: wall, agent avatar, desk,
operator visit point. The agent sits behind its desk facing the room; the
operator stands in front of it facing the agent.

### 5.2 Constants

| Constant | Value | Meaning |
|---|---|---|
| `DESK_PITCH` | 2.2 | distance between desk centres along a wall |
| `DESK_W` / `DESK_D` | 1.6 / 0.8 | desk slab footprint |
| `AVATAR_R` | 0.35 | agent capsule radius |
| `AVATAR_INSET` | 0.9 | avatar centre from the wall |
| `DESK_INSET` | 1.8 | desk centre from the wall |
| `VISIT_INSET` | 3.1 | operator stand point from the wall |
| `CORNER_GAP` | 2.2 | clear distance kept at each corner |
| `TABLE_MARGIN` | 3.0 | minimum clear distance from the table to any visit point |
| `TABLE_MAX_W` / `TABLE_MAX_D` | 8.0 / 4.0 | the table is capped so it does not dominate |
| `TABLE_MIN_HALF` | 1.5 | below this half-extent the table is omitted |
| `MIN_CLEARANCE` | 0.2 | the clearance every walk segment must keep |
| `WALK_SPEED` | 6.0 | operator walk speed, units per second |
| `CAMERA_AZIMUTH` | 45° | camera azimuth |
| `CAMERA_ELEVATION` | 35.264° | true isometric elevation |
| `VIEW_HEIGHT` | 14 | orthographic frustum height in world units |
| `CAMERA_RATE` | 6 | camera follow smoothing rate, per second |

These are the values the layout test asserts against. If an arithmetic
assumption in this document is wrong, the test fails and the constant is
corrected; nothing ships on the strength of the prose.

### 5.3 Side allocation

Let `n` be the roster size.

```
long  = ceil(n / 4)
short = max(0, ceil((n - 2 * long) / 2))
```

Capacity is `2 * long + 2 * short`, which is always at least `n`. Desks are
filled in the order north, east, south, west, each side taking as many as it
holds and spilling the remainder to the next side.

For the live crew, `n = 33`: `long = 9`, `short = 8`, capacity 34, so north 9,
east 8, south 9, west 7.

Room interior: `width = long * DESK_PITCH + 2 * CORNER_GAP`,
`depth = short * DESK_PITCH + 2 * CORNER_GAP`. For `n = 33` that is
24.2 by 22.0.

Desk centres on the north wall sit at
`x = -width / 2 + CORNER_GAP + DESK_PITCH * (i + 0.5)`,
`z = -depth / 2 + DESK_INSET`, with the avatar at `z = -depth / 2 + AVATAR_INSET`
and the visit point at `z = -depth / 2 + VISIT_INSET`. The other three walls are
the same construction rotated.

### 5.4 The meeting table

The table footprint is centred on the origin. Its half-extents are

```
halfW = min(TABLE_MAX_W / 2, width / 2 - VISIT_INSET - TABLE_MARGIN)
halfD = min(TABLE_MAX_D / 2, depth / 2 - VISIT_INSET - TABLE_MARGIN)
```

If either is below `TABLE_MIN_HALF`, `table` is `null` and the scene omits it —
a small crew has no room for a table plus a walking ring, and a 1-by-1 table
would be absurd. Otherwise the footprint is `[-halfW, halfW] × [-halfD, halfD]`,
which keeps it at least `TABLE_MARGIN` clear of every visit point.

For the live crew this gives `halfW = 4.0`, `halfD = 2.0`: an 8-by-4 table.
Crews below roughly 20 agents get no table; sub-project 4 must handle
`table === null`.

The table is inert geometry in this sub-project. Sub-project 4 walks the
operator to it and gathers participants around it.

### 5.5 Walk safety

Every path in this design is a chain of **adjacent** visit points. Adjacent
means consecutive in the roster, which by construction is consecutive around
the ring — including the wrap pair from the last index back to the first.

The layout module exposes the footprints and a `segmentClearance(a, b)` helper.
The test asserts every adjacent pair, wrap pair included, keeps at least
`MIN_CLEARANCE` from every footprint. Because every path is composed of
adjacent segments, that single assertion covers click-to-focus paths of any
length.

Footprints are axis-aligned rectangles. The avatar footprint is the avatar's
bounding square, which is conservative: clearing the square clears the circle.

## 6. Units

Each unit has one purpose, a stated interface, and no knowledge of the others
beyond that interface.

### 6.1 `dashboard/src/office/roster.ts` — pure

```ts
export interface AgentSlot {
  slotId: string        // "Designer-1", unique, from the record key
  role: string          // "Designer", from the payload, may repeat
  family: string        // "Designer", slotId with a trailing -<digits> removed
  index: number         // 0 for the base slot, 1 for -1, 2 for -2
  lastAction: string
  lastActiveAt: number
  taskId: string | null
}

export function toRoster(agents: Record<string, CompanyAgent> | null | undefined): AgentSlot[]
```

Ordering is a total order, so React keys and the walk order are stable:

1. leadership rank by `family`: `CEO` 0, `CFO` 1, `COO` 2, everything else 3;
2. `family`, `localeCompare`;
3. `index`, ascending;
4. `slotId`, `localeCompare` — the tie-break that makes it total.

A slot id is parsed with `/^(.*?)(?:-(\d+))?$/`. If the stripped family would
be empty the whole id is used as the family. Empty, null and undefined input
return an empty array rather than throwing.

### 6.2 `dashboard/src/office/layout.ts` — pure

```ts
export interface Vec2 { x: number; z: number }
export interface Footprint { kind: 'desk' | 'avatar' | 'table'; minX: number; maxX: number; minZ: number; maxZ: number }
export interface DeskPlacement {
  slotId: string
  order: number                      // position in the walk order
  wall: 'north' | 'east' | 'south' | 'west'
  facing: number                     // rotation about y, radians, pointing inward
  avatar: Vec2                       // agent centre
  desk: Vec2                         // desk centre
  visit: Vec2                        // where the operator stands
}
export interface OfficeLayout {
  desks: DeskPlacement[]
  room:  { minX: number; maxX: number; minZ: number; maxZ: number }
  table: { minX: number; maxX: number; minZ: number; maxZ: number } | null
  footprints: Footprint[]
}
export function layoutOffice(roster: AgentSlot[]): OfficeLayout
export function segmentClearance(layout: OfficeLayout, a: Vec2, b: Vec2): number
```

`n = 0` returns a minimal, non-degenerate room, no desks, no footprints and a
null table. No division by zero, no `NaN`.

### 6.3 `dashboard/src/office/walk.ts` — pure

```ts
export function walkPath(layout: OfficeLayout, from: number, to: number): Vec2[]
```

Returns the visit points from `from` to `to` going around the ring in the
shorter direction, inclusive, forward on a tie. An empty roster or an
out-of-range index returns an empty array.

### 6.4 `dashboard/src/office/store.ts` — pure

```ts
export function createOfficeStore(): {
  getFocus(): number
  subscribe(listener: () => void): () => void
  setCount(n: number): void          // roster size; 0 disables stepping
  setFocus(index: number): void
  next(): void
  prev(): void
}
export function reconcileFocus(previousSlotId: string | null, roster: AgentSlot[]): number
```

`next` and `prev` wrap modulo the count and are no-ops when the count is 0.
`setFocus` clamps to the count. `reconcileFocus` keeps the **same agent**
focused when the roster changes, rather than the same index, and returns 0 when
that agent is gone.

### 6.5 `dashboard/src/office/scene.ts` — three.js, no WebGL required

```ts
export function buildOffice(layout: OfficeLayout, roster: AgentSlot[]): {
  group: import('three').Group
  setStatus(slotId: string, lastAction: string): void
  dispose(): void
}
```

Geometries and materials are shared: one capsule geometry for all agents, one
material per status colour, one box geometry for all desks, and the table is a
box as well. The table is a box rather than a cylinder because its proven
clearance footprint is an axis-aligned rectangle: `segmentClearance` measures
against that rectangle, and a cylinder scaled to an ellipse would not match it,
so the walkability guarantee would no longer hold for the shape actually drawn.
`dispose` releases every geometry and material it created.

The status colour mapping is closed and total:

| `last_action` | Colour |
|---|---|
| `idle` | slate |
| `waiting` | amber |
| `talking` | sky |
| anything else | neutral grey |

No colour is invented for a value that has not been observed. `last_active_at`
of 0 renders as idle and is never formatted as a date.

### 6.6 `dashboard/src/office/OfficeCanvas.tsx` — React, owns the renderer

Props: `layout`, `roster`, `focusIndex`, `visible`, `onPick(slotId)`.

Owns the `WebGLRenderer`, the orthographic camera, the `requestAnimationFrame`
loop, a `ResizeObserver` on the container, raycast picking, and disposal on
unmount.

### 6.7 `dashboard/src/office/OfficePanel.tsx` and `OfficeFallback.tsx` — React, HTML only

`OfficePanel` props: `roster`, `focusIndex`, `onNext`, `onPrev`. It renders the
arrow buttons, the position counter and the focused-agent card. The card shows
the slot id, the role, the department (family), the status (`last_action`), the
current task as a short id or "none", the last-active time as a relative string
or "never", and the position as "7 of 33".

`OfficeFallback` props: `roster`, `focusIndex`, `onNext`, `onPrev`. It is the
whole office rendered as an HTML roster when WebGL is unavailable: the same
agents, the same arrows, the same card, no canvas. It is a separate exported
component precisely so a test can render it without a renderer.

Neither file imports three, so both render under `renderToStaticMarkup`.

### 6.8 `dashboard/src/office/OfficeView.tsx` — React, composes the rest

Owns the store, derives roster and layout, wires the keyboard, detects WebGL
availability, and renders either `OfficeCanvas` with `OfficePanel` over it, or
`OfficeFallback` alone.

## 7. Movement and camera

The arrows are HTML buttons over the canvas edges, not 3D geometry: they are
focusable, they are testable in the DOM, and they survive a WebGL failure.
`ArrowLeft` and `ArrowRight` do the same thing when the office has focus.

Initial focus is index 0, which by the roster order is the CEO. Forward on the
last agent wraps to the first; backward on the first wraps to the last.
Clicking an avatar in the scene focuses it and walks the operator there along
the ring.

The operator avatar walks the polyline from `walkPath` at `WALK_SPEED`. The
camera is orthographic at `CAMERA_AZIMUTH` and `CAMERA_ELEVATION`, its frustum
height is `VIEW_HEIGHT`, and its target follows the operator with
framerate-independent exponential smoothing at `CAMERA_RATE`, clamped to the
room bounds so the view never drifts into void. `VIEW_HEIGHT` is deliberately
smaller than the room's projected extent, so the camera genuinely follows
instead of sitting static.

## 8. Lifecycle

The office is a lazy chunk. `CompanyView` mounts it the first time the Office
tab opens and then keeps it mounted for the life of the page. Both the office
and `AgentRoster` live in the left region: the office is hidden with a CSS
class and the roster is conditionally rendered, so the office's React subtree
is never torn down by a tab switch.

While hidden, the render loop stops entirely — no `requestAnimationFrame`
scheduled, no GPU work. On becoming visible it re-measures the container before
resuming, because a hidden container has zero size and a stale canvas would
stretch. It also pauses on `document.visibilitychange`. On real unmount — the
operator navigating away from the Company page — the renderer, geometries and
materials are disposed.

## 9. Data flow and the churn guard

`CompanyView` already polls `/agents` every 5 s and holds the WebSocket. It
passes the agents record and `visible={tab === 'office'}` into the office.

The scene re-lays-out **only when the set of slot ids changes**, never when
status changes. Without that guard the 5 s poll would rebuild 33 desks every
five seconds. Status changes mutate avatar colour in place through
`setStatus`, and focus is reconciled by slot id through `reconcileFocus`.

## 10. Failure modes

| Condition | Behaviour |
|---|---|
| WebGL unavailable, or the renderer throws | `OfficeFallback` renders the same agents with the same arrows, not a blank panel |
| `webglcontextlost` | Rendering pauses; it resumes on `webglcontextrestored` |
| Zero agents | An explicit empty state, no arrows |
| `/agents` fetch failed | The empty state, retried by the existing 5 s poll |
| Company switched | The scene rebuilds against the new roster; focus is reconciled by slot id |
| `last_active_at` is 0 | Renders as idle and as "never", not as a timestamp from 1970 |
| Unseen `last_action` | Falls back to the neutral colour, never throws |

## 11. Page integration

`CompanyView` changes, all small:

* `type Tab` gains `'office'`, the tab array becomes
  `['office', 'log', 'team', 'catalog', 'pings']`, and the default becomes
  `'office'`.
* While `tab === 'office'` the left region shows the office and the right panel
  shows the focused-agent card. The other four tabs restore the roster on the
  left and their own content on the right. The left region is "the crew" — a
  list or a room — and the right is detail.
* `api.getAgents(id)` is added to `dashboard/src/lib/api.ts`, typed as
  `Record<string, CompanyAgent>`, replacing the raw `fetch`.
* `TeamView` keys its rows by slot id from `Object.entries`, fixing the
  duplicate-key defect.

## 12. Testing

The bar is that every claim in this document is checked by something that
fails loudly.

**Pure modules, `node --test`:**

* roster — the real 33-agent payload yields 33 entries with slot ids intact;
  leadership first; families grouped; base slot before `-1` before `-2`; no
  duplicate slot ids; unknown roles sort after leadership; a slot id with no
  numeric suffix; empty, null and undefined input.
* layout — every desk inside the room; no two footprints overlap; every visit
  point inside the room; the table disjoint from every visit point by at least
  `TABLE_MARGIN`; `table` null exactly when a half-extent falls below
  `TABLE_MIN_HALF`; `n = 0` produces no `NaN`; every adjacent visit-point pair
  including the wrap pair keeps at least `MIN_CLEARANCE` from every footprint.
* walk — forward on the last index wraps to 0; backward on 0 wraps to the last;
  the shorter direction is chosen; a tie goes forward; out-of-range and empty
  inputs return an empty array.
* store — `next`/`prev` wrap; no-op when the count is 0; `setFocus` clamps;
  `reconcileFocus` follows a slot id across a roster change and returns 0 when
  the agent is gone.

**Components, the existing esbuild + `renderToStaticMarkup` harness:**

* `OfficePanel` with the real roster renders the counter, both arrows and the
  focused card; the card shows the slot id, not only the role; the card for
  index 0 names the CEO.
* `OfficePanel` with an empty roster renders the empty state and no arrows.
* `OfficeFallback` with the real roster renders all 33 agents and both arrows.
* `OfficePanel` never renders `NaN` or `undefined`.

**Scene graph, Node, no WebGL:**

* `buildOffice` on the real roster yields 33 desks, 33 avatars and one table;
  no position is `NaN`; the group's bounding box matches `layout.room`; a
  second `buildOffice` after `dispose` still works.
* `buildOffice` on an empty roster yields a group with no desks and no table
  and does not throw.

**Real browser, against the deployed build, in the operator's Chrome:**

* Open Company, land on Office by default, screenshot.
* Step forward and backward, screenshot each, confirm the focused card and the
  counter agree with the scene.
* Switch to Log and back; confirm the canvas object is the same instance — no
  remount — and that no frame was rendered while hidden.
* Confirm the other four tabs still show the roster and their own content.

## 13. Build, measure, deploy

`npm i three @types/three`, then the usual cycle: one batch of implementation,
one test run, one commit, one build, one deploy, one measurement.

Measured, not assumed:

* the full dashboard suite green, 242 existing tests plus the new ones;
* `C:\Python314\python.exe scripts\check_drift.py --source-only` reports
  MANIFEST OK;
* the office ships as its own chunk and the other seven pages' bundle does not
  grow;
* `docker build`, `docker save`, `docker --context nas load -i`, then
  `docker compose -f docker-compose.nas.yml up -d --no-deps dashboard` on the
  NAS, then the two verification scripts and the browser pass.

## 14. Risks

| Risk | Mitigation |
|---|---|
| three.js adds real weight on first Office open | It is a lazy chunk; the size is measured in section 13 and reported, not hidden |
| Walking 33 agents with arrows is tedious | Click-to-focus on any avatar, plus the position counter; a jump list is deliberately not built yet |
| WebGL is unavailable on the operator's machine | `OfficeFallback`, asserted by a test |
| The layout constants are wrong for some crew size | The clearance and containment tests fail, and the constants are corrected |
| The 5 s poll churns the scene | The slot-id-set guard in section 9 |
| A small crew gets no meeting table | Stated in section 5.4; sub-project 4 must handle `table === null` |

## 15. Deliberately not built here

The message composer, voice, the meeting UI and the mid-job question box are
sub-projects 2 to 5. The focused-agent card in this sub-project is read-only.
A disabled composer is worse than none, so there is no placeholder control.

import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import {
  AVATAR_R,
  CAMERA_AZIMUTH,
  CAMERA_ELEVATION,
  CAMERA_RATE,
  VIEW_HEIGHT,
  WALK_SPEED,
  type OfficeLayout,
  type Rect,
  type Vec2,
} from './layout'
import { walkPath } from './walk'
import { buildOffice, makeAvatar, AVATAR_BODY, type Avatar, type OfficeScene } from './scene'
import {
  CHARACTER_FILES,
  OPERATOR_SHIRT,
  disposeCharacterAssets,
  dressAvatar,
  dressWalker,
  loadCharacterAssets,
  lookFor,
  resolveSlotId,
  type CharacterAsset,
  type Dressed,
  type Walker,
} from './characters'
import type { AgentSlot } from './roster'

export interface OfficeCanvasProps {
  layout: OfficeLayout
  roster: AgentSlot[]
  focusIndex: number
  visible: boolean
  onPick: (slotId: string) => void
  onWebglFailed: () => void
  /** The character models could not be loaded, so the room shows capsules. */
  onCharactersFailed?: () => void
}

interface SceneState {
  renderer: THREE.WebGLRenderer
  scene: THREE.Scene
  camera: THREE.OrthographicCamera
  office: OfficeScene
  operator: Avatar
  operatorGeo: THREE.BufferGeometry
  operatorMat: THREE.Material
  target: THREE.Vector3
  room: Rect
  path: Vec2[]
  pathIndex: number
  currentIndex: number
  operatorPos: THREE.Vector3
  /** Where the operator faces while it walks, and while it stands and looks
   *  at the agent it is visiting. */
  heading: number
  restHeading: number
  assets: CharacterAsset[]
  dressed: Dressed[]
  walker: Walker | null
  visible: boolean
  running: boolean
  raf: number
  lastTs: number
  tick: (ts: number) => void
  resize: () => void
  start: () => void
  stop: () => void
}

const DEG = Math.PI / 180
const AZ = CAMERA_AZIMUTH * DEG
const EL = CAMERA_ELEVATION * DEG
const CAMERA_DIR = new THREE.Vector3(
  Math.sin(AZ) * Math.cos(EL),
  Math.sin(EL),
  Math.cos(AZ) * Math.cos(EL),
)
const CAMERA_DISTANCE = 60
/** How long a lost WebGL context may stay unrestored before the canvas
 *  gives up and reports the failure. Without this timer a context that
 *  never returns leaves a frozen last frame with no fallback and no
 *  operator-visible signal. */
const CONTEXT_RESTORE_TIMEOUT_MS = 5000

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

/**
 * Where the character models are served from. Vite substitutes
 * `import.meta.env` at build time; under `node --test` there is no `env`,
 * so the optional access keeps the module importable without a bundler.
 */
function characterUrls(): string[] {
  const meta = import.meta as unknown as { env?: { BASE_URL?: string } }
  const base = meta.env?.BASE_URL ?? '/'
  const prefix = base.endsWith('/') ? base : `${base}/`
  return CHARACTER_FILES.map((file) => `${prefix}models/${file}`)
}

/**
 * A desk index that actually names a desk in a room of `deskCount` desks.
 *
 * `focusIndex` arrives as a prop whose clamp lives in a parent effect, so
 * for the render after a roster shrink it can still point past the end of
 * the room. Indexing `layout.desks` with it yields undefined and the old
 * fallback sat the operator at the (0,0) origin, inside the table. This
 * mirrors `resolveFocus` in OfficePanel.tsx so the room and the card name
 * the same agent: a finite index is floored and clamped to
 * [0, deskCount - 1], a non-finite index becomes 0, and an empty room
 * always yields 0.
 */
export function clampDeskIndex(deskCount: number, focusIndex: number): number {
  const n = Number.isFinite(deskCount) ? Math.floor(deskCount) : 0
  if (n <= 0) return 0
  const requested = Number.isFinite(focusIndex) ? Math.floor(focusIndex) : 0
  return Math.max(0, Math.min(n - 1, requested))
}

/**
 * The slot id under a normalized device coordinate, or null when nothing
 * pickable is hit. Callers pass the CURRENT office group: the room is
 * rebuilt when the slot id set changes, and a disposed group is empty, so
 * a captured group would silently pick nothing.
 */
export function pickSlotId(root: THREE.Object3D, camera: THREE.Camera, ndc: THREE.Vector2): string | null {
  const ray = new THREE.Raycaster()
  ray.setFromCamera(ndc, camera)
  const hit = ray.intersectObjects(root.children, true).find((h) => resolveSlotId(h.object) !== null)
  return hit ? resolveSlotId(hit.object) : null
}

/** Take the people out of the room and put them back in the room it has now.
 *  Called whenever the room is rebuilt, because a rebuild throws away every
 *  avatar the previous dressing was attached to. */
function dressAgents(st: SceneState): void {
  st.dressed.forEach((d) => d.dispose())
  st.dressed = []
  if (st.assets.length === 0) return
  const count = st.assets.length
  st.dressed = st.office
    .avatars()
    .map((avatar) => dressAvatar(avatar, st.assets, lookFor(avatar.slotId, count)))
    .filter((d): d is Dressed => d !== null)
}

function dressOperator(st: SceneState): void {
  st.walker?.dispose()
  st.walker = null
  if (st.assets.length === 0) return
  st.walker = dressWalker(st.operator, st.assets, lookFor('operator', st.assets.length), {
    shirt: OPERATOR_SHIRT,
  })
}

export function OfficeCanvas({
  layout,
  roster,
  focusIndex,
  visible,
  onPick,
  onWebglFailed,
  onCharactersFailed,
}: OfficeCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const stateRef = useRef<SceneState | null>(null)
  const onPickRef = useRef(onPick)
  const onFailRef = useRef(onWebglFailed)
  const onCharactersFailedRef = useRef(onCharactersFailed)
  onPickRef.current = onPick
  onFailRef.current = onWebglFailed
  onCharactersFailedRef.current = onCharactersFailed

  // Mount once: renderer, camera, loop, observers. Never torn down by a tab
  // switch; only by the page leaving the Company route.
  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true })
    } catch {
      onFailRef.current()
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    const canvas = renderer.domElement
    canvas.style.width = '100%'
    canvas.style.height = '100%'
    canvas.style.display = 'block'
    container.appendChild(canvas)

    const scene = new THREE.Scene()
    scene.background = new THREE.Color(0x0b1220)
    scene.add(new THREE.AmbientLight(0xffffff, 0.75))
    const key = new THREE.DirectionalLight(0xffffff, 1.1)
    key.position.set(8, 20, 6)
    scene.add(key)

    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200)
    const office = buildOffice(layout, roster)
    scene.add(office.group)

    const operatorGeo = new THREE.CapsuleGeometry(AVATAR_R, AVATAR_BODY, 4, 12)
    const operatorMat = new THREE.MeshStandardMaterial({ color: OPERATOR_SHIRT })
    const { root: operatorRoot, body: operatorBody } = makeAvatar('operator', operatorGeo, operatorMat)
    scene.add(operatorRoot)

    const start = layout.desks[0]?.visit ?? { x: 0, z: 0 }
    const firstFacing = layout.desks[0]?.facing ?? 0
    const state: SceneState = {
      renderer,
      scene,
      camera,
      office,
      operator: { slotId: 'operator', root: operatorRoot, body: operatorBody },
      operatorGeo,
      operatorMat,
      target: new THREE.Vector3(start.x, 0, start.z),
      room: layout.room,
      path: [],
      pathIndex: 0,
      currentIndex: 0,
      operatorPos: new THREE.Vector3(start.x, 0, start.z),
      heading: firstFacing + Math.PI,
      restHeading: firstFacing + Math.PI,
      assets: [],
      dressed: [],
      walker: null,
      visible: false,
      running: false,
      raf: 0,
      lastTs: 0,
      tick: () => {},
      resize: () => {},
      start: () => {},
      stop: () => {},
    }

    state.resize = () => {
      const w = container.clientWidth
      const h = container.clientHeight
      // A hidden container has zero size. Leave the last good size rather
      // than collapsing the frustum.
      if (w === 0 || h === 0) return
      renderer.setSize(w, h, false)
      const halfH = VIEW_HEIGHT / 2
      const aspect = w / h
      camera.top = halfH
      camera.bottom = -halfH
      camera.left = -halfH * aspect
      camera.right = halfH * aspect
      camera.updateProjectionMatrix()
    }

    // The single scheduling site. A frame is scheduled only while the
    // canvas is visible and the tab is in front, and never a second chain
    // while one is already pending. Hidden really means paused.
    const schedule = () => {
      if (!state.visible || document.hidden) return
      if (state.raf !== 0) return
      state.raf = requestAnimationFrame(state.tick)
    }

    const suspend = () => {
      state.running = false
      if (state.raf !== 0) {
        cancelAnimationFrame(state.raf)
        state.raf = 0
      }
    }

    const resume = () => {
      if (!state.visible || document.hidden) return
      state.running = true
      state.lastTs = 0
      schedule()
    }
    state.start = resume
    state.stop = suspend

    state.tick = (ts: number) => {
      // The frame that invoked this callback has fired; clear its id so
      // schedule() never sees a stale handle as a pending frame.
      state.raf = 0
      if (!state.running) return
      const dt = state.lastTs ? Math.min(0.1, (ts - state.lastTs) / 1000) : 0
      state.lastTs = ts

      let budget = WALK_SPEED * dt
      while (budget > 0 && state.pathIndex < state.path.length) {
        const goal = state.path[state.pathIndex]
        const dx = goal.x - state.operatorPos.x
        const dz = goal.z - state.operatorPos.z
        const dist = Math.hypot(dx, dz)
        if (dist <= budget) {
          state.operatorPos.x = goal.x
          state.operatorPos.z = goal.z
          budget -= dist
          state.pathIndex++
        } else {
          state.operatorPos.x += (dx / dist) * budget
          state.operatorPos.z += (dz / dist) * budget
          budget = 0
        }
      }
      state.operator.root.position.set(state.operatorPos.x, 0, state.operatorPos.z)

      // While there is somewhere left to go, face the way we are going;
      // once we arrive, turn to look at the agent we came to see.
      const walking = state.pathIndex < state.path.length
      if (walking) {
        const goal = state.path[state.pathIndex]
        const dx = goal.x - state.operatorPos.x
        const dz = goal.z - state.operatorPos.z
        if (dx !== 0 || dz !== 0) state.heading = Math.atan2(dx, dz)
      } else {
        state.heading = state.restHeading
      }
      state.walker?.setMoving(walking)
      state.walker?.face(state.heading, dt)
      state.walker?.update(dt)
      for (const dressed of state.dressed) dressed.update(dt)

      const k = 1 - Math.exp(-CAMERA_RATE * dt)
      state.target.x += (clamp(state.operatorPos.x, state.room.minX, state.room.maxX) - state.target.x) * k
      state.target.z += (clamp(state.operatorPos.z, state.room.minZ, state.room.maxZ) - state.target.z) * k
      camera.position.set(
        state.target.x + CAMERA_DIR.x * CAMERA_DISTANCE,
        state.target.y + CAMERA_DIR.y * CAMERA_DISTANCE,
        state.target.z + CAMERA_DIR.z * CAMERA_DISTANCE,
      )
      camera.lookAt(state.target)

      renderer.render(scene, camera)
      schedule()
    }

    const observer = new ResizeObserver(() => state.resize())
    observer.observe(container)

    const onPointerDown = (ev: PointerEvent) => {
      const rect = canvas.getBoundingClientRect()
      if (rect.width === 0 || rect.height === 0) return
      const ndc = new THREE.Vector2(
        ((ev.clientX - rect.left) / rect.width) * 2 - 1,
        -((ev.clientY - rect.top) / rect.height) * 2 + 1,
      )
      // Always pick against the CURRENT office group: the layout effect
      // rebuilds the room and disposes the previous one.
      const slotId = pickSlotId(state.office.group, camera, ndc)
      if (slotId !== null) onPickRef.current(slotId)
    }
    canvas.addEventListener('pointerdown', onPointerDown)

    let restoreTimer = 0
    const onContextLost = (ev: Event) => {
      ev.preventDefault()
      suspend()
      if (restoreTimer === 0) {
        restoreTimer = window.setTimeout(() => {
          restoreTimer = 0
          onFailRef.current()
        }, CONTEXT_RESTORE_TIMEOUT_MS)
      }
    }
    const onContextRestored = () => {
      if (restoreTimer !== 0) {
        clearTimeout(restoreTimer)
        restoreTimer = 0
      }
      state.resize()
      resume()
    }
    canvas.addEventListener('webglcontextlost', onContextLost)
    canvas.addEventListener('webglcontextrestored', onContextRestored)

    // The people arrive after the room does. Until they do the capsules
    // stand in, and if they never arrive the capsules stay.
    let disposed = false
    container.dataset.characters = 'loading'
    loadCharacterAssets(characterUrls()).then(({ assets, failed }) => {
      if (disposed) return
      state.assets = assets
      container.dataset.characters = assets.length > 0 ? 'ready' : 'failed'
      if (assets.length === 0) {
        console.warn('office: no character model could be loaded, showing capsules instead', failed)
        onCharactersFailedRef.current?.()
        return
      }
      if (failed.length > 0) {
        console.warn('office: some character models did not load', failed)
      }
      dressAgents(state)
      dressOperator(state)
    })

    stateRef.current = state
    state.resize()

    return () => {
      disposed = true
      suspend()
      if (restoreTimer !== 0) {
        clearTimeout(restoreTimer)
        restoreTimer = 0
      }
      observer.disconnect()
      canvas.removeEventListener('pointerdown', onPointerDown)
      canvas.removeEventListener('webglcontextlost', onContextLost)
      canvas.removeEventListener('webglcontextrestored', onContextRestored)
      state.dressed.forEach((d) => d.dispose())
      state.dressed = []
      state.walker?.dispose()
      state.walker = null
      disposeCharacterAssets(state.assets)
      state.assets = []
      state.office.dispose()
      state.operatorGeo.dispose()
      state.operatorMat.dispose()
      renderer.dispose()
      // Release the context after the listeners above are gone, so the
      // simulated loss event cannot start the escalation timer and report
      // a WebGL failure during a normal teardown.
      renderer.forceContextLoss()
      if (canvas.parentNode) canvas.parentNode.removeChild(canvas)
      stateRef.current = null
    }
    // The scene is rebuilt by the layout effect below; this effect must run
    // exactly once for the life of the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Rebuild the room only when the layout object changes, which OfficeView
  // guarantees happens only when the slot id set changes.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    const previous = st.office
    // The people belong to the room they were put in, so they leave with it.
    st.dressed.forEach((d) => d.dispose())
    st.dressed = []
    previous.dispose()
    st.scene.remove(previous.group)
    st.office = buildOffice(layout, roster)
    st.scene.add(st.office.group)
    dressAgents(st)
    st.room = layout.room
    const safe = clampDeskIndex(layout.desks.length, focusIndex)
    const at = layout.desks[safe]?.visit ?? { x: 0, z: 0 }
    st.operatorPos.set(at.x, 0, at.z)
    st.target.set(at.x, 0, at.z)
    st.path = []
    st.pathIndex = 0
    st.currentIndex = safe
    st.restHeading = (layout.desks[safe]?.facing ?? 0) + Math.PI
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout])

  // A status change recolours an avatar in place. It never rebuilds the room.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    for (const s of roster) st.office.setStatus(s.slotId, s.lastAction)
  }, [roster])

  // Stepping walks the operator along the ring to the newly focused desk.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    const safe = clampDeskIndex(layout.desks.length, focusIndex)
    const current = st.currentIndex
    if (!Number.isInteger(current) || current < 0 || current >= layout.desks.length) {
      // The room changed under the operator (e.g. a roster shrink left
      // currentIndex past the end). walkPath would return [] and leave the
      // operator stranded, so snap to the focused desk's visit point and
      // make that the whole path instead of walking from a desk that no
      // longer exists.
      const at = layout.desks[safe]?.visit
      if (at) {
        st.operatorPos.set(at.x, 0, at.z)
        st.target.set(at.x, 0, at.z)
        st.path = [at]
      } else {
        st.path = []
      }
      st.pathIndex = 0
      st.currentIndex = safe
      st.restHeading = (layout.desks[safe]?.facing ?? 0) + Math.PI
      return
    }
    st.path = walkPath(layout, current, safe)
    st.pathIndex = 0
    st.currentIndex = safe
    st.restHeading = (layout.desks[safe]?.facing ?? 0) + Math.PI
  }, [focusIndex, layout])

  // Hidden means paused: no frame is scheduled at all.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    st.visible = visible
    if (visible) {
      st.resize()
      st.start()
    } else {
      st.stop()
    }
  }, [visible])

  useEffect(() => {
    const onVisibility = () => {
      const st = stateRef.current
      if (!st) return
      if (document.hidden) {
        st.stop()
      } else if (st.visible) {
        st.resize()
        st.start()
      }
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [])

  return <div ref={containerRef} className="h-full w-full" data-testid="office-canvas" />
}

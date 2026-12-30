/**
 * REGENERATES THE OFFICE CHARACTER MODELS.
 *
 * The office ships two low-poly people. Their source is the Quaternius
 * "Animated Men" / "Animated Women" packs (CC0 1.0, public domain), taken
 * from a pinned commit of the `bstrauss23/quaternius-models` mirror, which
 * converted the original FBX to self-contained GLB.
 *
 * The upstream files are ~1.5 MB each and almost all of that is animation:
 * eleven clips of 126 channels each, of which the office uses two. This
 * script cuts them down to what the room actually plays:
 *
 *   1. keeps only the clips named in the config;
 *   2. drops every channel whose output is constant AND equal to the target
 *      node's rest transform, which is a no-op for the mixer but is ~70% of
 *      the animation bytes and ~70% of the per-frame mixer work;
 *   3. deduplicates identical accessors, so the 126 copies of one time array
 *      collapse to one;
 *   4. drops TEXCOORD_0, because no material in these packs has a texture;
 *   5. drops KHR_materials_specular, so every material is a plain
 *      MeshStandardMaterial and the room needs one shader, not two.
 *
 * Nothing here touches the geometry, the skin, the rest pose or the bones,
 * so the model still stands exactly where it stood.
 *
 * Usage:
 *   node scripts/prepare-characters.mjs            # download, verify, strip
 *   node scripts/prepare-characters.mjs --cache D  # reuse files already in D
 *
 * The outputs are committed, so a normal `npm run build` never needs the
 * network. Run this only to change which model or which clips ship.
 */
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const DASHBOARD = resolve(HERE, '..')
const CONFIG = join(HERE, 'characters.config.json')
const OUT_DIR = join(DASHBOARD, 'public', 'models')

const COMPONENTS = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 }
const COMPONENT_BYTES = { 5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4 }
/** What a node transform is when the glTF omits it. */
const REST = { translation: [0, 0, 0], rotation: [0, 0, 0, 1], scale: [1, 1, 1] }
/** Float tolerance for "this keyframe equals that one". Deliberately tight:
 *  a channel that is merely close is kept, because dropping it would move
 *  the pose by however much it differs. */
const EPSILON = 1e-6

const GLB_MAGIC = 0x46546c67
const CHUNK_JSON = 0x4e4f534a
const CHUNK_BIN = 0x004e4942

function readGlb(buf) {
  if (buf.readUInt32LE(0) !== GLB_MAGIC) throw new Error('not a GLB file')
  if (buf.readUInt32LE(4) !== 2) throw new Error('only glTF 2.0 is supported')
  let offset = 12
  let json = null
  let bin = null
  while (offset + 8 <= buf.length) {
    const length = buf.readUInt32LE(offset)
    const type = buf.readUInt32LE(offset + 4)
    const data = buf.subarray(offset + 8, offset + 8 + length)
    if (type === CHUNK_JSON) json = JSON.parse(data.toString('utf8'))
    else if (type === CHUNK_BIN) bin = data
    offset += 8 + length
  }
  if (!json) throw new Error('GLB has no JSON chunk')
  if (!bin) bin = Buffer.alloc(0)
  return { json, bin }
}

function writeGlb(json, bin) {
  const jsonBuf = Buffer.from(JSON.stringify(json), 'utf8')
  const jsonPad = (4 - (jsonBuf.length % 4)) % 4
  const jsonChunk = Buffer.concat([jsonBuf, Buffer.alloc(jsonPad, 0x20)])
  const binPad = (4 - (bin.length % 4)) % 4
  const binChunk = Buffer.concat([bin, Buffer.alloc(binPad, 0)])
  const total = 12 + 8 + jsonChunk.length + 8 + binChunk.length
  const out = Buffer.alloc(total)
  out.writeUInt32LE(GLB_MAGIC, 0)
  out.writeUInt32LE(2, 4)
  out.writeUInt32LE(total, 8)
  out.writeUInt32LE(jsonChunk.length, 12)
  out.writeUInt32LE(CHUNK_JSON, 16)
  jsonChunk.copy(out, 20)
  const binHeader = 20 + jsonChunk.length
  out.writeUInt32LE(binChunk.length, binHeader)
  out.writeUInt32LE(CHUNK_BIN, binHeader + 4)
  binChunk.copy(out, binHeader + 8)
  return out
}

/** The tightly packed bytes of one accessor, de-interleaved if it has to be. */
function accessorBytes(json, bin, index) {
  const a = json.accessors[index]
  if (a.sparse) throw new Error(`accessor ${index} is sparse; this script does not handle sparse accessors`)
  const view = json.bufferViews[a.bufferView]
  const comps = COMPONENTS[a.type]
  const elemSize = comps * COMPONENT_BYTES[a.componentType]
  const stride = view.byteStride ?? elemSize
  const base = (view.byteOffset ?? 0) + (a.byteOffset ?? 0)
  if (stride === elemSize) return Buffer.from(bin.subarray(base, base + a.count * elemSize))
  const out = Buffer.alloc(a.count * elemSize)
  for (let i = 0; i < a.count; i++) {
    bin.copy(out, i * elemSize, base + i * stride, base + i * stride + elemSize)
  }
  return out
}

/** Float32 view of an accessor. Only valid for componentType 5126. */
function accessorFloats(json, bin, index) {
  const a = json.accessors[index]
  if (a.componentType !== 5126) throw new Error(`accessor ${index} is not float32`)
  const bytes = accessorBytes(json, bin, index)
  return new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4)
}

/**
 * True when this channel animates nothing: every keyframe carries the same
 * value AND that value is the transform the node already has. Removing it
 * leaves the pose exactly where it was.
 */
function channelIsNoOp(json, bin, animation, channel) {
  const sampler = animation.samplers[channel.sampler]
  if (sampler.interpolation === 'CUBICSPLINE') return false
  const out = json.accessors[sampler.output]
  const comps = COMPONENTS[out.type]
  const values = accessorFloats(json, bin, sampler.output)
  for (let k = 1; k < out.count; k++) {
    for (let c = 0; c < comps; c++) {
      if (Math.abs(values[k * comps + c] - values[c]) > EPSILON) return false
    }
  }
  const node = json.nodes[channel.target.node]
  const rest = node[channel.target.path] ?? REST[channel.target.path]
  if (!rest) return false
  for (let c = 0; c < comps; c++) {
    if (Math.abs(values[c] - rest[c]) > EPSILON) return false
  }
  return true
}

function strip(json, bin, keepClips) {
  const kept = json.animations.filter((a) => keepClips.includes(a.name))
  if (kept.length !== keepClips.length) {
    const have = json.animations.map((a) => a.name).join(', ')
    throw new Error(`wanted clips ${keepClips.join(', ')}; the file has ${have}`)
  }

  const newAccessors = []
  const newBufferViews = []
  const chunks = []
  let cursor = 0
  const byContent = new Map()

  /** Copy one accessor into the new buffer, sharing it when the bytes match. */
  const useAccessor = (oldIndex) => {
    const a = json.accessors[oldIndex]
    const bytes = accessorBytes(json, bin, oldIndex)
    const key = createHash('sha1')
      .update(JSON.stringify([a.componentType, a.type, a.count, a.normalized ?? false]))
      .update(bytes)
      .digest('hex')
    const existing = byContent.get(key)
    if (existing !== undefined) return existing
    const pad = (4 - (cursor % 4)) % 4
    if (pad > 0) {
      chunks.push(Buffer.alloc(pad))
      cursor += pad
    }
    const view = { buffer: 0, byteOffset: cursor, byteLength: bytes.length }
    const oldView = json.bufferViews[a.bufferView]
    if (oldView.target !== undefined) view.target = oldView.target
    newBufferViews.push(view)
    chunks.push(bytes)
    cursor += bytes.length
    const accessor = { bufferView: newBufferViews.length - 1, componentType: a.componentType, count: a.count, type: a.type }
    if (a.normalized !== undefined) accessor.normalized = a.normalized
    if (a.min !== undefined) accessor.min = a.min
    if (a.max !== undefined) accessor.max = a.max
    newAccessors.push(accessor)
    const index = newAccessors.length - 1
    byContent.set(key, index)
    return index
  }

  const meshes = json.meshes.map((mesh) => ({
    ...mesh,
    primitives: mesh.primitives.map((p) => {
      const attributes = {}
      for (const [name, index] of Object.entries(p.attributes)) {
        if (name.startsWith('TEXCOORD_')) continue
        attributes[name] = useAccessor(index)
      }
      const primitive = { attributes }
      if (p.indices !== undefined) primitive.indices = useAccessor(p.indices)
      if (p.material !== undefined) primitive.material = p.material
      if (p.mode !== undefined) primitive.mode = p.mode
      if (p.targets) throw new Error('morph targets are not supported')
      return primitive
    }),
  }))

  const skins = json.skins.map((skin) => {
    const next = { ...skin }
    if (skin.inverseBindMatrices !== undefined) next.inverseBindMatrices = useAccessor(skin.inverseBindMatrices)
    return next
  })

  let droppedChannels = 0
  let keptChannels = 0
  const animations = []
  for (const animation of kept) {
    const samplers = []
    const channels = []
    for (const channel of animation.channels) {
      if (channelIsNoOp(json, bin, animation, channel)) {
        droppedChannels++
        continue
      }
      const sampler = animation.samplers[channel.sampler]
      samplers.push({
        input: useAccessor(sampler.input),
        output: useAccessor(sampler.output),
        interpolation: sampler.interpolation ?? 'LINEAR',
      })
      channels.push({ sampler: samplers.length - 1, target: { ...channel.target } })
      keptChannels++
    }
    if (channels.length > 0) animations.push({ name: animation.name, channels, samplers })
  }

  const materials = json.materials.map((m) => {
    const next = { ...m }
    delete next.extensions
    return next
  })

  const out = {
    asset: json.asset,
    scene: json.scene ?? 0,
    scenes: json.scenes,
    nodes: json.nodes,
    meshes,
    materials,
    accessors: newAccessors,
    bufferViews: newBufferViews,
    buffers: [{ byteLength: 0 }],
  }
  if (skins.length > 0) out.skins = skins
  if (animations.length > 0) out.animations = animations

  const binOut = Buffer.concat(chunks)
  out.buffers[0].byteLength = binOut.length

  return { json: out, bin: binOut, stats: { droppedChannels, keptChannels, animations: animations.map((a) => a.name) } }
}

/** Re-read what we just wrote and prove it is what we meant to ship. */
function verify(buf, source) {
  const { json, bin } = readGlb(buf)
  const problems = []
  if (json.images || json.textures) problems.push('the stripped file still has textures')
  if (json.extensionsUsed) problems.push(`unexpected extensions: ${json.extensionsUsed.join(', ')}`)
  for (const mesh of json.meshes) {
    for (const p of mesh.primitives) {
      for (const name of Object.keys(p.attributes)) {
        if (name.startsWith('TEXCOORD_')) problems.push(`a primitive still carries ${name}`)
      }
    }
  }
  const names = (json.animations ?? []).map((a) => a.name)
  if (names.join(',') !== source.keepClips.join(',')) problems.push(`clips are ${names.join(', ')}`)
  if (json.meshes.length !== source.meshes) problems.push(`mesh count ${json.meshes.length}`)
  if ((json.skins ?? []).length !== source.skins) problems.push(`skin count ${(json.skins ?? []).length}`)
  if (problems.length > 0) throw new Error(`verification failed for ${source.out}: ${problems.join('; ')}`)
  let verts = 0
  let tris = 0
  for (const mesh of json.meshes) {
    for (const p of mesh.primitives) {
      verts += json.accessors[p.attributes.POSITION].count
      tris += json.accessors[p.indices].count / 3
    }
  }
  return { clips: names, verts, tris, joints: json.skins?.[0]?.joints.length ?? 0, binBytes: bin.length }
}

async function fetchSource(source, cacheDir) {
  const cached = cacheDir ? join(cacheDir, `${source.id}.glb`) : null
  if (cached && existsSync(cached)) return readFileSync(cached)
  const res = await fetch(source.url)
  if (!res.ok) throw new Error(`${source.url} returned ${res.status}`)
  return Buffer.from(await res.arrayBuffer())
}

async function main() {
  const argv = process.argv.slice(2)
  const cacheFlag = argv.indexOf('--cache')
  const cacheDir = cacheFlag >= 0 ? argv[cacheFlag + 1] : null
  const config = JSON.parse(readFileSync(CONFIG, 'utf8'))

  mkdirSync(OUT_DIR, { recursive: true })
  for (const source of config.sources) {
    const raw = await fetchSource(source, cacheDir)
    const digest = createHash('sha256').update(raw).digest('hex')
    if (digest !== source.sha256) {
      throw new Error(`${source.out}: source sha256 ${digest} does not match the pinned ${source.sha256}`)
    }
    const { json, bin } = readGlb(raw)
    const stripped = strip(json, bin, source.keepClips)
    const out = writeGlb(stripped.json, stripped.bin)
    const report = verify(out, source)
    writeFileSync(join(OUT_DIR, source.out), out)
    console.log(
      `${source.out}: ${raw.length} -> ${out.length} bytes ` +
        `(${Math.round((1 - out.length / raw.length) * 100)}% smaller), ` +
        `${report.verts} verts, ${report.tris} tris, ${report.joints} joints, ` +
        `clips ${report.clips.join(', ')}, ` +
        `${stripped.stats.keptChannels} channels kept, ${stripped.stats.droppedChannels} no-op channels dropped`,
    )
  }
}

await main()

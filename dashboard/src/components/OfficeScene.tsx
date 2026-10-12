// 2D top-down office scene using Phaser 3.
// 7 agent sprites, each in their own "room", animated based on
// the agent's `last_action` from the WebSocket stream.

import { useEffect, useRef } from 'react'
import Phaser from 'phaser'
import { CompanyAgent, LogMessage } from '../lib/api'

interface Props {
  agents: CompanyAgent[]
  log: LogMessage[]
}

const ROLE_COLORS: Record<string, number> = {
  CEO: 0x10b981, CFO: 0xf59e0b, COO: 0x8b5cf6,
  Designer: 0xec4899, Copywriter: 0x06b6d4, QC: 0xef4444, Sales: 0x84cc16,
}

const ROLE_ROOMS: Record<string, { x: number; y: number; label: string }> = {
  CEO:      { x: 0,   y: 0,   label: 'CEO Office' },
  CFO:      { x: 200, y: 0,   label: 'CFO Office' },
  COO:      { x: 400, y: 0,   label: 'COO Office' },
  Designer: { x: 0,   y: 200, label: 'Design Studio' },
  Copywriter: { x: 200, y: 200, label: 'Copy Desk' },
  QC:       { x: 400, y: 200, label: 'QC Lab' },
  Sales:    { x: 0,   y: 400, label: 'Sales Floor' },
}

export function OfficeScene({ agents, log }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const gameRef = useRef<Phaser.Game | null>(null)
  const agentGfxRef = useRef<Record<string, Phaser.GameObjects.Container>>({})
  const stateGfxRef = useRef<Record<string, Phaser.GameObjects.Text>>({})

  useEffect(() => {
    if (!containerRef.current) return

    const config: Phaser.Types.Core.GameConfig = {
      type: Phaser.AUTO,
      parent: containerRef.current,
      width: 600,
      height: 600,
      backgroundColor: '#0a0e1a',
      scene: {
        create: function (this: Phaser.Scene) {
          // Draw rooms
          Object.entries(ROLE_ROOMS).forEach(([role, room]) => {
            const g = this.add.graphics()
            g.lineStyle(1, 0x1f2937, 1)
            g.strokeRect(room.x, room.y, 200, 200)
            g.fillStyle(0x111827, 0.5)
            g.fillRect(room.x, room.y, 200, 200)
            this.add.text(room.x + 8, room.y + 6, room.label, {
              fontSize: '10px', color: '#64748b',
            })
          })
          // Draw agent sprites (circles for v0)
          Object.entries(ROLE_ROOMS).forEach(([role, room]) => {
            const color = ROLE_COLORS[role] ?? 0xffffff
            const container = this.add.container(room.x + 100, room.y + 100)
            const c = this.add.circle(0, 0, 18, color)
            const ring = this.add.circle(0, 0, 24, color, 0)
            ring.setStrokeStyle(2, color)
            const label = this.add.text(0, 30, role, {
              fontSize: '10px', color: '#e2e8f0',
            }).setOrigin(0.5)
            const stateLabel = this.add.text(0, 42, 'idle', {
              fontSize: '9px', color: '#94a3b8',
            }).setOrigin(0.5)
            container.add([ring, c, label, stateLabel])
            agentGfxRef.current[role] = container
            stateGfxRef.current[role] = stateLabel
          })
        }
      },
    }
    const game = new Phaser.Game(config)
    gameRef.current = game

    return () => {
      game.destroy(true)
      agentGfxRef.current = {}
      stateGfxRef.current = {}
    }
  }, [])

  // Animate agents based on their last_action
  useEffect(() => {
    const scene = gameRef.current?.scene.scenes[0]
    if (!scene) return
    for (const a of agents) {
      const gfx = agentGfxRef.current[a.role]
      const stateLabel = stateGfxRef.current[a.role]
      if (!gfx || !stateLabel) continue
      // Pulse if active (thinking/calling_tool)
      if (['thinking', 'calling_tool', 'talking'].includes(a.last_action)) {
        scene.tweens.add({
          targets: gfx,
          scale: { from: 1, to: 1.15 },
          duration: 400,
          yoyo: true,
          repeat: -1,
        })
      } else {
        scene.tweens.killTweensOf(gfx)
        gfx.setScale(1)
      }
      stateLabel.setText(a.last_action)
    }
  }, [agents])

  // Show "messages in flight" as floating bubbles above the room of
  // the sender (using the most recent 5 messages)
  useEffect(() => {
    const scene = gameRef.current?.scene.scenes[0]
    if (!scene) return
    const recent = log.slice(-5)
    // simple: just update each agent's state label to "msg" briefly
    // when they sent a message. The state from agents already reflects this.
    // Could add floating bubble animations in v0.1.
    void recent
  }, [log])

  return <div ref={containerRef} className="w-full h-full" />
}

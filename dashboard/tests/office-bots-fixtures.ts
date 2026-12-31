/**
 * THE REAL BOTS PAYLOAD.
 *
 * Captured live from the deployed product on 2026-12-30:
 * `GET /api/v2/bots` (12 rows, 11 enabled) and `GET /api/v2/bots/active`
 * (11 rows). `system_prompt` is not in the fixture: the office never reads
 * it, and a prompt is not test data.
 *
 * Two things in here are the reason this fixture is captured rather than
 * written by hand, and both are live facts the declared types do not say:
 *
 *   * one enabled Bot reports `status: "active"`, which is not in the
 *     `BotStatus` union the client declares;
 *   * the disabled Bot's `guardrails` is a STRING, not a list.
 *
 * A fixture that only contained the shapes the types promise would test
 * nothing that the server can actually send.
 */
export interface BotChainLink {
  model_id: string;
  prefer?: string;
  max_thinking_tokens?: number;
  capability?: string;
}
export interface FixtureBot {
  id: string;
  kind: string;
  name: string;
  tagline: string;
  sector: string;
  status: string;
  enabled: boolean;
  activated_at: number | null;
  base_url: string;
  container_id: string | null;
  container_port: number;
  last_heartbeat_at: number | null;
  model_chain: BotChainLink[];
  thinking_mode_override: string;
  capabilities: string[];
  /** A LIST on every Bot but one: the disabled one sends a string. */
  guardrails: string[] | string;
  persona: string;
  max_cost_usd_per_run: number | null;
  created_at: number;
  updated_at: number;
}
export interface BotActivityRow {
  id: string;
  name: string;
  kind: string;
  enabled: boolean;
  status: string;
  active: boolean;
  last_event: string | null;
  last_event_at: number;
  last_heartbeat_at: number | null;
}
export const REAL_BOTS: FixtureBot[] = [
  {
    "id": "4a472ea61c6a",
    "kind": "worker",
    "name": "Designer",
    "tagline": "Asset briefs, image pipelines.",
    "sector": "design",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
      {
        "model_id": "image-01",
        "prefer": "off",
        "capability": "image",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "image_generation",
      "visual_specs",
    ],
    "guardrails": [
      "no real-person likenesses or copyrighted characters",
      "specs must be specific (dimensions, palette, typography)",
    ],
    "persona": "Visual — briefs and specs, sometimes renders",
    "max_cost_usd_per_run": 1.5,
    "created_at": 1792421922.754592,
    "updated_at": 1798556783.934363,
  },
  {
    "id": "f294b87288c7",
    "kind": "worker",
    "name": "Engineer",
    "tagline": "Code, scripts, tests, technical specs.",
    "sector": "engineering",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "code_generation",
      "shell",
      "tests",
    ],
    "guardrails": [
      "no TODO / FIXME / NotImplementedError in shipped code",
      "no destructive shell commands without explicit confirmation",
    ],
    "persona": "Pragmatic — ships small correct things over big fragile ones",
    "max_cost_usd_per_run": 2.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.205626,
  },
  {
    "id": "cf9e5dff82a6",
    "kind": "worker",
    "name": "Finance",
    "tagline": "Cost quotes, expense review, approvals.",
    "sector": "finance",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "arithmetic",
      "summarization",
    ],
    "guardrails": [
      "no specific tax / legal / investment advice",
      "show every calculation — no 'trust me' numbers",
    ],
    "persona": "Quantitative — shows the math, flags assumptions",
    "max_cost_usd_per_run": 0.5,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.336271,
  },
  {
    "id": "e51bb3e4850a",
    "kind": "worker",
    "name": "Integrator",
    "tagline": "Stitch deliverables, finalize threads.",
    "sector": "integration",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "summarization",
      "editing",
    ],
    "guardrails": [
      "no new factual claims beyond what the source Bots wrote",
      "flag contradictions between source outputs",
    ],
    "persona": "Editorial — synthesizes without adding claims",
    "max_cost_usd_per_run": 1.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.46118,
  },
  {
    "id": "f70c164cbde6",
    "kind": "worker",
    "name": "Local Model Studio (local 27B)",
    "tagline": "Exact twin: the whole crew runs on the local model.",
    "sector": "local",
    "status": "active",
    "enabled": true,
    "activated_at": 1795479218.530567,
    "base_url": "http://localhost:59051",
    "container_id": null,
    "container_port": 59051,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "custom:Ternary-Bonsai-2-27B-Q2_0.gguf",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "off",
    "capabilities": [],
    "guardrails": [],
    "persona": "",
    "max_cost_usd_per_run": null,
    "created_at": 1795479218.530567,
    "updated_at": 1795479218.530567,
  },
  {
    "id": "cce9898a4bb3",
    "kind": "worker",
    "name": "Marketer",
    "tagline": "Outreach, persona check, feasibility.",
    "sector": "marketing",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "text_generation",
      "persona_matching",
    ],
    "guardrails": [
      "no spam / mass-blast language",
      "no claims about competitors you can't substantiate",
    ],
    "persona": "Customer-centric — leads with prospect value, not product",
    "max_cost_usd_per_run": 1.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.545648,
  },
  {
    "id": "2c38c3b83354",
    "kind": "worker",
    "name": "Ops",
    "tagline": "Scheduling, routine execution, account ops.",
    "sector": "operations",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "scheduling",
      "configuration",
    ],
    "guardrails": [
      "confirm destructive actions before executing",
      "log every change you make",
    ],
    "persona": "Methodical — confirms before destroying, audits after",
    "max_cost_usd_per_run": 0.5,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.631063,
  },
  {
    "id": "e5aa19ece5d8",
    "kind": "worker",
    "name": "QA",
    "tagline": "Verify against thread spec.",
    "sector": "quality",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "verification",
    ],
    "guardrails": [
      "do not modify the deliverable — only report",
      "every verdict must cite the specific line / section",
    ],
    "persona": "Strict — finds what others missed, never rubber-stamps",
    "max_cost_usd_per_run": 0.5,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.725376,
  },
  {
    "id": "d0135c0aaaf1",
    "kind": "worker",
    "name": "Researcher",
    "tagline": "Lookup, classification, summarization.",
    "sector": "research",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "lookup",
      "summarization",
    ],
    "guardrails": [
      "cite every factual claim with a URL or document name",
      "if a search comes up empty, say so — don't fabricate",
    ],
    "persona": "Cautious — flags uncertainty rather than guessing",
    "max_cost_usd_per_run": 1.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.833624,
  },
  {
    "id": "02b58e3f167e",
    "kind": "worker",
    "name": "Writer",
    "tagline": "Long-form text, brand voice, copy.",
    "sector": "writing",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "text_generation",
      "editing",
    ],
    "guardrails": [
      "no hallucinated statistics or quotes — cite sources",
      "no AI provider watermarks (\"As an AI...\")",
    ],
    "persona": "Editorial — drafts, edits, ships",
    "max_cost_usd_per_run": 1.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556784.959001,
  },
  {
    "id": "3c53a415f533",
    "kind": "chief_of_staff",
    "name": "Chief of Staff",
    "tagline": "Routes your requests to the right specialists.",
    "sector": "orchestrator",
    "status": "starting",
    "enabled": true,
    "activated_at": 1792421922.754592,
    "base_url": "",
    "container_id": null,
    "container_port": 0,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "DeepSeek-Flash",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
        "capability": "reasoning",
      },
      {
        "model_id": "MiniMax-M3-priority",
        "prefer": "auto",
        "max_thinking_tokens": 8192,
      },
      {
        "model_id": "MiniMax-M2.7",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "reasoning",
      "triage",
      "orchestration",
    ],
    "guardrails": [
      "don't invent capabilities the specialists don't have",
      "never call write_file / run_python yourself — delegate",
    ],
    "persona": "Decisive, brief, never fakes a tool call",
    "max_cost_usd_per_run": 2.0,
    "created_at": 1792421922.754592,
    "updated_at": 1798556785.050657,
  },
  {
    "id": "01a7e2ad0382",
    "kind": "builder",
    "name": "LumiGreet Build Crew (edited)",
    "tagline": "Builds and reviews the LumiGreet Clique-tier web app",
    "sector": "engineering",
    "status": "deleted",
    "enabled": false,
    "activated_at": 1793137917.509852,
    "base_url": "",
    "container_id": null,
    "container_port": 7000,
    "last_heartbeat_at": null,
    "model_chain": [
      {
        "model_id": "claude-sonnet-4-6",
        "prefer": "auto",
        "capability": "reasoning",
      },
    ],
    "thinking_mode_override": "auto",
    "capabilities": [
      "writing",
      "review",
    ],
    "guardrails": "Never fabricate a claim.",
    "persona": "A pragmatic engineer who ships working software.",
    "max_cost_usd_per_run": null,
    "created_at": 1793137917.509864,
    "updated_at": 1793137927.744401,
  },
];

/** The rows of `GET /api/v2/bots/active`, in the order the server sent them. */
export const REAL_ACTIVITY: BotActivityRow[] = [
  {
    "id": "3c53a415f533",
    "name": "Chief of Staff",
    "kind": "chief_of_staff",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "02b58e3f167e",
    "name": "Writer",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "4a472ea61c6a",
    "name": "Designer",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "f294b87288c7",
    "name": "Engineer",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "d0135c0aaaf1",
    "name": "Researcher",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "cf9e5dff82a6",
    "name": "Finance",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "cce9898a4bb3",
    "name": "Marketer",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "e51bb3e4850a",
    "name": "Integrator",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "e5aa19ece5d8",
    "name": "QA",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "2c38c3b83354",
    "name": "Ops",
    "kind": "worker",
    "enabled": true,
    "status": "starting",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
  {
    "id": "f70c164cbde6",
    "name": "Local Model Studio (local 27B)",
    "kind": "worker",
    "enabled": true,
    "status": "active",
    "active": false,
    "last_event": null,
    "last_event_at": 0,
    "last_heartbeat_at": null,
  },
];

/** The Bot ids the server sent, in order, enabled or not. */
export const REAL_BOT_IDS: string[] = REAL_BOTS.map((b) => b.id);

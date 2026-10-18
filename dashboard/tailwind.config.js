/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // Legacy v0.8.x tokens. `border-border` resolves to #1f2937 — keep
        // these working for CompanyDetail/Onboarding/CompaniesList.
        bg: '#0a0e1a',
        surface: '#111827',
        border: '#1f2937',
        accent: '#10b981',
        warn: '#f59e0b',
        danger: '#ef4444',
        // v2 Bot-first tokens. Resolved at runtime from CSS vars declared
        // inside `.v2-scope` (see v2/theme.css), so the actual color comes
        // from the design doc. We DO NOT override `border` here so legacy
        // views keep using #1f2937; v2 views use `border-[var(--border)]`.
        'bg-elev': 'var(--bg-elev)',
        'bg-card': 'var(--card)',
        'bg-card-hover': 'var(--card-hover)',
        'text-text': 'var(--text)',
        'text-muted': 'var(--text-muted)',
        'text-dim': 'var(--text-dim)',
        'accent-soft': 'var(--accent-soft)',
        'violet': 'var(--violet)',
        'violet-soft': 'var(--violet-soft)',
        'cyan': 'var(--cyan)',
        'cyan-soft': 'var(--cyan-soft)',
        'amber': 'var(--amber)',
        'amber-soft': 'var(--amber-soft)',
        'danger-soft': 'var(--danger-soft)',
        'border-strong': 'var(--border-strong)',
      },
      fontFamily: {
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      borderRadius: {
        lg: 'var(--radius-lg)',
        md: 'var(--radius-md)',
      },
      animation: {
        'pulse-soft': 'pulse-soft 3s ease-in-out infinite',
      },
      keyframes: {
        'pulse-soft': {
          '0%, 100%': { opacity: '0.65' },
          '50%': { opacity: '1' },
        },
      },
    },
  },
  plugins: [],
}
/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: 'rgb(var(--bg-obsidian) / <alpha-value>)',
        panel: 'rgb(var(--bg-panel) / <alpha-value>)',
        elevated: 'rgb(var(--bg-elevated) / <alpha-value>)',
        hairline: 'rgb(var(--border-hairline) / <alpha-value>)',
        ivory: 'rgb(var(--text-ivory) / <alpha-value>)',
        muted: 'rgb(var(--text-muted) / <alpha-value>)',
        champagne: 'rgb(var(--accent-champagne) / <alpha-value>)',
        ctaBg: 'rgb(var(--btn-primary-bg) / <alpha-value>)',
        ctaHover: 'rgb(var(--btn-primary-hover) / <alpha-value>)',
        ctaFg: 'rgb(var(--btn-primary-fg) / <alpha-value>)',
        emeraldGlow: '#059669',
        amberWarm: '#D97706',
        copper: '#EA580C',
        titanium: '#64748B',
        bronze: '#92400E',
        slateIntel: '#64748B',
      },
      textColor: {
        champagne: 'rgb(var(--accent-champagne-text) / <alpha-value>)',
      },
      fontFamily: {
        display: ['"Bricolage Grotesque"', 'sans-serif'],
        sans: ['"Inter"', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'monospace'],
      },
      boxShadow: {
        panel: 'var(--shadow-panel)',
        glow: 'var(--shadow-glow)',
        emerald: '0 0 18px rgba(5, 150, 105, 0.25)',
      },
    },
  },
  plugins: [],
};

// The IDE's Tailwind theme. A classic script loaded right after the Tailwind
// CDN script in index.html (which defines `tailwind`), before any styled markup.
tailwind.config = {
    theme: {
        extend: {
            colors: {
                bg: '#18181b',
                sidebar: '#27272a',
                editor: '#1e1e1e',
                accent: '#8b5cf6',
                border: '#3f3f46',
                'code-bg': '#0f0f11'
            },
            fontFamily: {
                mono: ['"Fira Code"', 'Consolas', 'Monaco', 'monospace'],
                sans: ['Inter', 'system-ui', 'sans-serif']
            }
        }
    }
};

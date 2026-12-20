/* Единый набор линейных иконок (Lucide-стиль, stroke-width: 1.75) + 5 авторских SVG-индикаторов настроения */
(function () {
  const attrs = 'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"';

  const ICONS = {
    sun: `<svg ${attrs}><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`,
    calendar: `<svg ${attrs}><rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>`,
    sparkles: `<svg ${attrs}><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/></svg>`,
    user: `<svg ${attrs}><circle cx="12" cy="8" r="4"/><path d="M5 20c0-3.5 3.1-6 7-6s7 2.5 7 6"/></svg>`,
    x: `<svg ${attrs}><path d="M18 6 6 18M6 6l12 12"/></svg>`,
    check: `<svg ${attrs}><path d="M20 6 9 17l-5-5"/></svg>`,
    checkCircle: `<svg ${attrs}><circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/></svg>`,
    alert: `<svg ${attrs}><path d="M12 9v4m0 4h.01"/><path d="M10.3 3.9 1.8 18.2A2 2 0 0 0 3.5 21h17a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0Z"/></svg>`,
    chevronLeft: `<svg ${attrs}><path d="m15 18-6-6 6-6"/></svg>`,
    chevronRight: `<svg ${attrs}><path d="m9 18 6-6-6-6"/></svg>`,
    bookmark: `<svg ${attrs}><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`,
    bookmarkFilled: `<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`,
    wind: `<svg ${attrs}><path d="M17.7 7.7A2.5 2.5 0 1 1 19 12H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/><path d="M12.6 19.4A2 2 0 1 0 14 16H2"/></svg>`,
    heart: `<svg viewBox="0 0 24 24" fill="currentColor" stroke="none"><path d="M12 21s-7.2-4.6-9.5-9.1C.8 8.3 2.9 4.5 6.8 4.5c2.2 0 3.8 1.2 5.2 2.9 1.4-1.7 3-2.9 5.2-2.9 3.9 0 6 3.8 4.3 7.4C19.2 16.4 12 21 12 21z"/></svg>`,
    heartEmpty: `<svg ${attrs}><path d="M12 21s-7.2-4.6-9.5-9.1C.8 8.3 2.9 4.5 6.8 4.5c2.2 0 3.8 1.2 5.2 2.9 1.4-1.7 3-2.9 5.2-2.9 3.9 0 6 3.8 4.3 7.4C19.2 16.4 12 21 12 21z"/></svg>`,
    clock: `<svg ${attrs}><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`,
    shield: `<svg ${attrs}><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`,
    bell: `<svg ${attrs}><path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>`,
    download: `<svg ${attrs}><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/></svg>`,
    edit: `<svg ${attrs}><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`,
    trash: `<svg ${attrs}><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>`,
    leaf: `<svg ${attrs}><path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/></svg>`,
    flame: `<svg ${attrs}><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.07-2.14-.22-4.05 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.15.43-2.29 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>`,
    moon: `<svg ${attrs}><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`,
    arrowRight: `<svg ${attrs}><path d="M5 12h14m-7-7 7 7-7 7"/></svg>`,
    plus: `<svg ${attrs}><path d="M12 5v14M5 12h14"/></svg>`,
    lightbulb: `<svg ${attrs}><path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6M10 22h4"/></svg>`,
    refresh: `<svg ${attrs}><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M8 16H3v5"/></svg>`,
  };

  function moodSvg(level, size = 28) {
    const colors = { 1: "#B84239", 2: "#D4724E", 3: "#C8A03B", 4: "#5B9A78", 5: "#2D6A4F" };
    const mouths = {
      1: '<path d="M8.5 16.5c1.1-1.6 2.3-2.2 3.5-2.2s2.4.6 3.5 2.2"/>',
      2: '<path d="M8.5 15.8c1.1-.8 2.3-1.1 3.5-1.1s2.4.3 3.5 1.1"/>',
      3: '<path d="M8.5 15h7"/>',
      4: '<path d="M8.5 14.3c1.1 1 2.3 1.4 3.5 1.4s2.4-.4 3.5-1.4"/>',
      5: '<path d="M8 13.7c1.2 2 2.5 2.8 4 2.8s2.8-.8 4-2.8"/>',
    };
    const c = colors[level] || colors[3];
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="${c}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9.5" fill="${c}" fill-opacity="0.12"/><circle cx="9" cy="9.8" r="0.9" fill="${c}" stroke="none"/><circle cx="15" cy="9.8" r="0.9" fill="${c}" stroke="none"/>${mouths[level] || mouths[3]}</svg>`;
  }

  window.UnHabitIcons = {
    get: (name) => ICONS[name] || "",
    moodSvg,
  };
})();

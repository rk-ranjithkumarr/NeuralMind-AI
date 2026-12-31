/* NeuralMind AI — Centralized Design Token & Theme Engine */
window.NeuralMindTheme = (() => {
  const STORAGE_KEY = "neuralmind_theme_v2";

  const PRESETS = {
    "graphite-copper": {
      label: "Graphite & Copper",
      mode: "dark",
      tokens: {
        bg: "#0e1116",
        surface: "#151a22",
        text: "#eef1f6",
        border: "#273040",
        accent: "#d98a4c",
      },
    },
    "alabaster-ink": {
      label: "Alabaster & Sienna",
      mode: "light",
      tokens: {
        bg: "#f6f4ef",
        surface: "#ffffff",
        text: "#171b22",
        border: "#ddd8ce",
        accent: "#b55828",
      },
    },
    "evergreen-studio": {
      label: "Evergreen Slate",
      mode: "dark",
      tokens: {
        bg: "#0c1311",
        surface: "#131e1b",
        text: "#ebf2ef",
        border: "#233630",
        accent: "#4bb084",
      },
    },
    "nordic-paper": {
      label: "Nordic Mist",
      mode: "light",
      tokens: {
        bg: "#f1f4f8",
        surface: "#ffffff",
        text: "#121824",
        border: "#d5dde8",
        accent: "#2557a7",
      },
    },
    "midnight-steel": {
      label: "Midnight Steel",
      mode: "dark",
      tokens: {
        bg: "#0b1017",
        surface: "#121924",
        text: "#edf1f7",
        border: "#253143",
        accent: "#5590d6",
      },
    },
  };

  const DEFAULT_CONFIG = {
    preset: "graphite-copper",
    mode: "dark",
    custom: { ...PRESETS["graphite-copper"].tokens },
  };

  function normalizeHex(hex, fallback) {
    if (!hex || typeof hex !== "string") return fallback;
    const clean = hex.trim();
    if (/^#[0-9a-fA-F]{6}$/.test(clean)) return clean.toLowerCase();
    return fallback;
  }

  function hexToRgb(hex) {
    const clean = normalizeHex(hex, "#000000").slice(1);
    return {
      r: parseInt(clean.slice(0, 2), 16),
      g: parseInt(clean.slice(2, 4), 16),
      b: parseInt(clean.slice(4, 6), 16),
    };
  }

  function rgbToHex(r, g, b) {
    const clamp = (n) => Math.max(0, Math.min(255, Math.round(n)));
    return (
      "#" +
      [clamp(r), clamp(g), clamp(b)]
        .map((v) => v.toString(16).padStart(2, "0"))
        .join("")
    );
  }

  function mix(hexA, hexB, weightB) {
    const a = hexToRgb(hexA);
    const b = hexToRgb(hexB);
    const w = Math.max(0, Math.min(1, weightB));
    return rgbToHex(
      a.r * (1 - w) + b.r * w,
      a.g * (1 - w) + b.g * w,
      a.b * (1 - w) + b.b * w
    );
  }

  function luminance(hex) {
    const { r, g, b } = hexToRgb(hex);
    const toLin = (c) => {
      const s = c / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b);
  }

  function buildTokens(themeConfig) {
    const cfg = themeConfig || DEFAULT_CONFIG;
    const presetObj = PRESETS[cfg.preset] || PRESETS["graphite-copper"];
    const base = {
      bg: normalizeHex(cfg.custom?.bg, presetObj.tokens.bg),
      surface: normalizeHex(cfg.custom?.surface, presetObj.tokens.surface),
      text: normalizeHex(cfg.custom?.text, presetObj.tokens.text),
      border: normalizeHex(cfg.custom?.border, presetObj.tokens.border),
      accent: normalizeHex(cfg.custom?.accent, presetObj.tokens.accent),
    };

    const isLight = cfg.mode === "light" || luminance(base.bg) > 0.45;
    const accentRgb = hexToRgb(base.accent);
    const accentLum = luminance(base.accent);

    const sidebarBg = isLight ? mix(base.bg, base.surface, 0.35) : mix(base.bg, "#000000", 0.14);
    const elevated = isLight ? mix(base.surface, base.bg, 0.48) : mix(base.surface, "#ffffff", 0.045);
    const inputBg = isLight ? mix(base.bg, "#ffffff", 0.65) : mix(base.bg, base.surface, 0.4);
    const borderStrong = isLight ? mix(base.border, "#000000", 0.14) : mix(base.border, "#ffffff", 0.12);
    const textSecondary = mix(base.text, base.bg, isLight ? 0.34 : 0.32);
    const textMuted = mix(base.text, base.bg, isLight ? 0.52 : 0.52);
    const accentHover = isLight ? mix(base.accent, "#000000", 0.12) : mix(base.accent, "#ffffff", 0.14);
    const accentSoft = `rgba(${accentRgb.r}, ${accentRgb.g}, ${accentRgb.b}, ${isLight ? 0.12 : 0.14})`;
    const accentBorder = `rgba(${accentRgb.r}, ${accentRgb.g}, ${accentRgb.b}, ${isLight ? 0.32 : 0.36})`;
    const accentContrast = accentLum > 0.42 ? "#111419" : "#ffffff";
    const userBubble = isLight ? mix(base.surface, base.accent, 0.09) : mix(base.surface, base.accent, 0.14);
    const codeBg = isLight ? mix(base.bg, "#1a202c", 0.05) : mix(base.bg, "#000000", 0.28);

    return {
      isLight,
      cssVars: {
        "--bg-app": base.bg,
        "--bg-sidebar": sidebarBg,
        "--bg-surface": base.surface,
        "--bg-elevated": elevated,
        "--bg-input": inputBg,
        "--border-subtle": base.border,
        "--border-strong": borderStrong,
        "--text-primary": base.text,
        "--text-secondary": textSecondary,
        "--text-muted": textMuted,
        "--accent": base.accent,
        "--accent-hover": accentHover,
        "--accent-soft": accentSoft,
        "--accent-border": accentBorder,
        "--accent-contrast": accentContrast,
        "--user-bubble": userBubble,
        "--assistant-bubble": base.surface,
        "--code-bg": codeBg,
        "--success": isLight ? "#1f8558" : "#40a97c",
        "--success-soft": isLight ? "rgba(31,133,88,0.12)" : "rgba(64,169,124,0.14)",
        "--warning": isLight ? "#b97316" : "#dba047",
        "--warning-soft": isLight ? "rgba(185,115,22,0.12)" : "rgba(219,160,71,0.15)",
        "--danger": isLight ? "#c43d3d" : "#e06868",
        "--danger-soft": isLight ? "rgba(196,61,61,0.12)" : "rgba(224,104,104,0.15)",
        "--info": isLight ? "#2a69ac" : "#5a9bd6",
        "--info-soft": isLight ? "rgba(42,105,172,0.12)" : "rgba(90,155,214,0.15)",
        "--chart-1": base.accent,
        "--chart-2": isLight ? "#2c7a7b" : "#52a89c",
        "--chart-3": isLight ? "#2557a7" : "#6b93d6",
        "--chart-4": isLight ? "#8d6334" : "#c5985f",
        "--shadow-sm": isLight ? "0 1px 3px rgba(15,23,42,0.06)" : "0 2px 8px rgba(0,0,0,0.28)",
        "--shadow-md": isLight ? "0 8px 24px rgba(15,23,42,0.08)" : "0 12px 32px rgba(0,0,0,0.42)",
      },
      base,
    };
  }

  function apply(themeConfig, persistLocal = true) {
    const cfg = {
      preset: themeConfig?.preset || DEFAULT_CONFIG.preset,
      mode: themeConfig?.mode || DEFAULT_CONFIG.mode,
      custom: { ...DEFAULT_CONFIG.custom, ...(themeConfig?.custom || {}) },
    };
    const { isLight, cssVars } = buildTokens(cfg);
    const root = document.documentElement;
    Object.entries(cssVars).forEach(([k, v]) => root.style.setProperty(k, v));
    root.dataset.themeMode = isLight ? "light" : "dark";
    root.dataset.themePreset = cfg.preset;
    if (persistLocal) {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
      } catch {}
    }
    return cfg;
  }

  function loadLocal() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) return JSON.parse(raw);
    } catch {}
    return structuredClone(DEFAULT_CONFIG);
  }

  function getPreset(name) {
    const p = PRESETS[name] || PRESETS["graphite-copper"];
    return {
      preset: name in PRESETS ? name : "graphite-copper",
      mode: p.mode,
      custom: { ...p.tokens },
    };
  }

  function toggleLightDark(currentConfig) {
    const nextMode = currentConfig.mode === "light" ? "dark" : "light";
    if (nextMode === "light") {
      return getPreset("alabaster-ink");
    }
    return getPreset("graphite-copper");
  }

  return {
    PRESETS,
    DEFAULT_CONFIG,
    apply,
    loadLocal,
    getPreset,
    toggleLightDark,
    buildTokens,
  };
})();

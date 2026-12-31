import { useCallback, useEffect, useState } from 'react';

/** The looks of the dashboard. Only colours and shapes change: every page works the same in each. */
export type ThemeName = 'studio' | 'soft' | 'glass' | 'indigo' | 'classic';

export const THEMES: { name: ThemeName; label: string }[] = [
  { name: 'studio', label: 'Studio' },
  { name: 'soft', label: 'Soft Light' },
  { name: 'glass', label: 'Glass' },
  { name: 'indigo', label: 'Indigo Studio' },
  { name: 'classic', label: 'Classic' },
];

// Not the old key 'wt-theme': everybody starts in the new look once and can go back to the old one.
const STORAGE_KEY = 'wt-look';
const CHANGED = 'wt-theme-changed';

export function savedTheme(): ThemeName {
  try {
    const kept = window.localStorage.getItem(STORAGE_KEY);
    return THEMES.find((t) => t.name === kept)?.name ?? 'studio';
  } catch {
    return 'studio';
  }
}

/** Put the look on the page: index.css styles `html[data-theme='studio']`, `'soft'`, `'glass'` and `'indigo'`. */
export function applyTheme(theme: ThemeName): void {
  document.documentElement.dataset.theme = theme;
}

export function useTheme(): [ThemeName, (theme: ThemeName) => void] {
  const [theme, setThemeState] = useState<ThemeName>(savedTheme);

  useEffect(() => {
    const follow = () => setThemeState(savedTheme());
    window.addEventListener(CHANGED, follow);
    return () => window.removeEventListener(CHANGED, follow);
  }, []);

  const setTheme = useCallback((next: ThemeName) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // A browser that keeps nothing still shows the look until the page is reloaded.
    }
    applyTheme(next);
    setThemeState(next);
    window.dispatchEvent(new Event(CHANGED));
  }, []);

  return [theme, setTheme];
}

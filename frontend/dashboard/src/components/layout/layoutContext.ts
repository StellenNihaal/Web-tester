import { createContext, useContext } from 'react';

export interface LayoutState {
  /** Slides the sidebar over the page on a small screen. */
  openMenu: () => void;
}

export const LayoutContext = createContext<LayoutState>({ openMenu: () => {} });

export function useLayout(): LayoutState {
  return useContext(LayoutContext);
}

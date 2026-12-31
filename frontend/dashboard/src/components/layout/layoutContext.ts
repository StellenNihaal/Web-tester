import { createContext, useContext } from 'react';

export interface LayoutState {
  /** The sidebar is folded away on a wide screen. */
  sidebarHidden: boolean;
  openMenu: () => void;
}

export const LayoutContext = createContext<LayoutState>({ sidebarHidden: false, openMenu: () => {} });

export function useLayout(): LayoutState {
  return useContext(LayoutContext);
}

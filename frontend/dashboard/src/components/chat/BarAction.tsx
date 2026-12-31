import { useEffect, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { BAR_ACTION_ID } from './barActionId';

/** Puts the main button of a tab into the bar above it. */
export function BarAction({ children }: { children: ReactNode }) {
  const [place, setPlace] = useState<HTMLElement | null>(null);
  useEffect(() => setPlace(document.getElementById(BAR_ACTION_ID)), []);
  return place && createPortal(children, place);
}

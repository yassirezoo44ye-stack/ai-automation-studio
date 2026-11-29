import { useSyncExternalStore, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { subscribe, getSlot, getServerSlot } from "./pageActionsSlot";

/**
 * The app top bar owns one slot for the page's primary action, so every
 * screen keeps its main button in the same place. The shell registers the
 * slot element with `registerPageActionsSlot` (a ref callback); pages render
 * into it with <PageActions>. Outside the shell (tests, standalone renders)
 * the actions render inline instead.
 */
export function PageActions({ children }: { children: ReactNode }) {
  const slot = useSyncExternalStore(subscribe, getSlot, getServerSlot);
  if (slot) return createPortal(children, slot);
  return <div className="page-actions--inline">{children}</div>;
}

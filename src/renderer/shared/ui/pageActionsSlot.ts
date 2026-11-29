/** Registry for the top-bar slot that holds the page's primary action. */
let slotEl: HTMLElement | null = null;
const listeners = new Set<() => void>();

export function registerPageActionsSlot(el: HTMLElement | null) {
  if (slotEl === el) return;
  slotEl = el;
  listeners.forEach(fn => fn());
}

export function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
export const getSlot = () => slotEl;
export const getServerSlot = () => null;


import type { ComponentPropsWithoutRef, ReactNode } from "react";
import "./barrel-button.css";

const rolls = new WeakMap<HTMLSpanElement, Animation>();

/** The label rolls independently: native click, submit, focus and layout stay put. */
// eslint-disable-next-line react-refresh/only-export-components
export function rollButtonLabel(button: HTMLButtonElement) {
  if (button.disabled || window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return;
  const label = button.querySelector<HTMLSpanElement>(":scope > .barrel-action__label");
  if (!label || typeof label.animate !== "function") return;

  rolls.get(label)?.cancel();
  const roll = label.animate([
    { transform: "perspective(360px) rotateX(0deg)" },
    { transform: "perspective(360px) rotateX(-360deg)" },
  ], { duration: 340, easing: "cubic-bezier(.3,.06,.28,1)" });
  rolls.set(label, roll);
}

export function BarrelLabel({ children }: { children: ReactNode }) {
  return <span className="barrel-action__label">{children}</span>;
}

export function BarrelEmoji({ emoji }: { emoji: string }) {
  return <span className="barrel-action__emoji" aria-hidden="true">{emoji}</span>;
}

export function BarrelButton({
  children, className, onClick, type = "button", emoji, ...props
}: ComponentPropsWithoutRef<"button"> & { emoji?: string }) {
  return (
    <button
      {...props}
      type={type}
      className={className ? `barrel-action ${className}` : "barrel-action"}
      onClick={event => {
        rollButtonLabel(event.currentTarget);
        onClick?.(event);
      }}
    >
      {emoji && <BarrelEmoji emoji={emoji} />}
      <BarrelLabel>{children}</BarrelLabel>
    </button>
  );
}

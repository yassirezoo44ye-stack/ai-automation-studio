import type { ReactNode } from "react";
import { GoldButton } from "../gold";

export function SubmitButton({
  loading, disabled, children, loadingText, emoji, fullWidth = true,
}: {
  loading: boolean;
  disabled?: boolean;
  children: ReactNode;
  loadingText?: ReactNode;
  fullWidth?: boolean;
  emoji?: string;
}) {
  return (
    <GoldButton type="submit" emoji={emoji} disabled={loading || disabled} style={fullWidth ? { width: "100%" } : undefined}>
      {loading ? (loadingText ?? "Working…") : children}
    </GoldButton>
  );
}

/** Keep the two-line brand lockup in the same reading order in LTR and RTL. */
export function BrandWordmark({ className }: { className?: string }) {
  return (
    <bdi dir="ltr" className={`brand-wordmark${className ? ` ${className}` : ""}`}>
      <span>flow</span>{" "}<span className="brand-wordmark__suffix">tk</span>
    </bdi>
  );
}

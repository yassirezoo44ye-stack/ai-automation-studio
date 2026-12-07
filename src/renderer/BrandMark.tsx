interface Props {
  size?: number;
  style?: React.CSSProperties;
  label?: string;
}

/** Shared mark. Adjacent wordmarks supply the name except in icon-only contexts. */
export default function BrandMark({ size = 48, style, label }: Props) {
  return (
    <img
      src="/flow-tk-mark.svg"
      alt={label ?? ""}
      width={size}
      height={size}
      draggable={false}
      style={{ flexShrink: 0, ...style }}
    />
  );
}

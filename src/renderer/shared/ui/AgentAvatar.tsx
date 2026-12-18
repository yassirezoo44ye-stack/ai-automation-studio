import { C } from "../../shared/lib/theme";
const AGENT_COLORS = [
  [C.blue,"#1a2040"], [C.purple,"#2a1a40"], [C.green,"#0a2a1e"],
  [C.pink,"#2a0a1e"], [C.orange,"#2a1500"], [C.sky,"#0a1e2a"],
];

export function AgentAvatar({ name, avatar, size = 44 }: { name: string; avatar?: string; size?: number }) {
  const idx = name.charCodeAt(0) % AGENT_COLORS.length;
  const [fg, bg] = AGENT_COLORS[idx];
  return (
    <div style={{ width: size, height: size, borderRadius: size * 0.27, background: bg, border: `1.5px solid ${fg}33`,
      display: "flex", alignItems: "center", justifyContent: "center",
      fontSize: size * 0.38, fontWeight: 700, color: fg, flexShrink: 0 }}>
      {avatar === "luffy" ? (
        <svg aria-hidden="true" width={size * 0.9} height={size * 0.9} viewBox="0 0 48 48" fill="none">
          <path d="M8 21c0-10 7-17 16-17s16 7 16 17v9c0 8-7 14-16 14S8 38 8 30v-9Z" fill="#E8B18C" />
          <path d="M8 22c-3-1-5 1-4 5 1 3 3 4 5 3m31-8c3-1 5 1 4 5-1 3-3 4-5 3" fill="#E8B18C" stroke="#342319" strokeWidth="2" />
          <path d="M8 21c0-10 6-17 16-17s16 7 16 17l-5-4-3 5-5-5-4 5-5-5-4 5-2-3Z" fill="#28231F" />
          <path d="M5 13c2-6 9-9 19-9s17 3 19 9l-3 3H8l-3-3Z" fill="#F3C84B" stroke="#342319" strokeWidth="2" />
          <path d="M6 13h36v4H6z" fill="#B93E32" />
          <path d="M18 25h2m8 0h2" stroke="#342319" strokeWidth="2.5" strokeLinecap="round" />
          <path d="M19 34c3 3 7 3 10 0" stroke="#8D342C" strokeWidth="2" strokeLinecap="round" />
          <path d="m14 28 3 2m-3 2 3-2" stroke="#9F4738" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      ) : avatar || name.charAt(0).toUpperCase()}
    </div>
  );
}

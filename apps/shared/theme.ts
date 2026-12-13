import { Platform, StyleSheet } from "react-native";

export const SERIF_FONT = Platform.OS === "ios" ? "Georgia" : "serif";

export const COLORS = {
  bg: "#F6F2EA",
  card: "#FFFFFF",
  surfaceSoft: "#EFECE4",
  sand: "#EAE4D8",
  navy: "#0F2B46",
  teal: "#0E7C7B",
  tealSoft: "#E4F2F0",
  amber: "#B4691E",
  amberSoft: "#FBF3E4",
  red: "#B93829",
  redSoft: "#FCEBE8",
  green: "#1F7A4C",
  greenSoft: "#E6F4EC",
  text: "#1A242F",
  muted: "#6F6A61",
  border: "#E5DFD3",
};

export const sharedStyles = StyleSheet.create({
  screen: {
    flex: 1,
    backgroundColor: COLORS.bg,
  },
  content: {
    padding: 18,
    paddingBottom: 36,
    gap: 16,
    maxWidth: 720,
    width: "100%",
    alignSelf: "center",
  },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 18,
    padding: 18,
    borderWidth: 1,
    borderColor: COLORS.border,
    gap: 12,
    shadowColor: "#2C2416",
    shadowOpacity: 0.05,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
  },
  softPanel: {
    backgroundColor: COLORS.surfaceSoft,
    borderRadius: 14,
    padding: 14,
    gap: 8,
  },
  eyebrow: {
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 1.5,
    textTransform: "uppercase",
    color: COLORS.muted,
  },
  serifDisplay: {
    fontFamily: SERIF_FONT,
    fontSize: 28,
    lineHeight: 34,
    fontWeight: "600",
    color: COLORS.navy,
  },
  heading: {
    fontFamily: SERIF_FONT,
    fontSize: 20,
    fontWeight: "600",
    color: COLORS.navy,
  },
  subheading: {
    fontSize: 15,
    fontWeight: "700",
    color: COLORS.navy,
  },
  muted: {
    fontSize: 13,
    lineHeight: 18,
    color: COLORS.muted,
  },
  rowBetween: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 10,
  },
  rowWrap: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  badge: {
    paddingHorizontal: 11,
    paddingVertical: 5,
    borderRadius: 999,
    alignSelf: "flex-start",
  },
  badgeText: {
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.4,
    ...(Platform.OS === "web" ? ({ userSelect: "none", cursor: "pointer" } as Record<string, string>) : {}),
  },
  btnPrimary: {
    backgroundColor: COLORS.navy,
    paddingVertical: 13,
    paddingHorizontal: 20,
    borderRadius: 999,
    alignItems: "center",
    justifyContent: "center",
    ...(Platform.OS === "web" ? ({ cursor: "pointer", userSelect: "none" } as Record<string, string>) : {}),
  },
  btnTeal: {
    backgroundColor: COLORS.teal,
    paddingVertical: 13,
    paddingHorizontal: 20,
    borderRadius: 999,
    alignItems: "center",
    justifyContent: "center",
    ...(Platform.OS === "web" ? ({ cursor: "pointer", userSelect: "none" } as Record<string, string>) : {}),
  },
  btnOutline: {
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.card,
    paddingVertical: 10,
    paddingHorizontal: 16,
    borderRadius: 999,
    alignItems: "center",
    justifyContent: "center",
    ...(Platform.OS === "web" ? ({ cursor: "pointer", userSelect: "none" } as Record<string, string>) : {}),
  },
  btnDanger: {
    backgroundColor: COLORS.red,
    paddingVertical: 12,
    paddingHorizontal: 18,
    borderRadius: 999,
    alignItems: "center",
    justifyContent: "center",
    ...(Platform.OS === "web" ? ({ cursor: "pointer", userSelect: "none" } as Record<string, string>) : {}),
  },
  btnTextLight: {
    color: "#FFFFFF",
    fontWeight: "700",
    fontSize: 13,
    letterSpacing: 0.3,
    ...(Platform.OS === "web" ? ({ userSelect: "none", cursor: "pointer" } as Record<string, string>) : {}),
  },
  btnTextDark: {
    color: COLORS.navy,
    fontWeight: "600",
    fontSize: 13,
    ...(Platform.OS === "web" ? ({ userSelect: "none", cursor: "pointer" } as Record<string, string>) : {}),
  },
  input: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 11,
    backgroundColor: COLORS.bg,
    fontSize: 14,
    color: COLORS.text,
  },
});

export function formatMoney(paise: number): string {
  const rupees = (paise || 0) / 100;
  return `₹${rupees.toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export interface RoomStatusTone {
  bg: string;
  fg: string;
  border: string;
  label: string;
}

const ROOM_STATUS_TONES: Record<string, RoomStatusTone> = {
  DIRTY: { bg: COLORS.redSoft, fg: COLORS.red, border: "#F0B6AE", label: "DIRTY" },
  CLEANING: { bg: COLORS.amberSoft, fg: COLORS.amber, border: "#EBC88B", label: "CLEANING" },
  PRE_CHECK: { bg: "#F3EEFF", fg: "#6D28D9", border: "#D2BFFC", label: "PRE-CHECK" },
  LIGHT_CLEANING: { bg: "#F3EEFF", fg: "#6D28D9", border: "#D2BFFC", label: "PRE-CHECK" },
  CLEAN: { bg: COLORS.greenSoft, fg: COLORS.green, border: "#A7DAB9", label: "CLEANED" },
  RESERVED: { bg: "#E0E7FF", fg: "#3730A3", border: "#A5B4FC", label: "RESERVED" },
  OCCUPIED: { bg: COLORS.tealSoft, fg: COLORS.teal, border: "#9FD5D0", label: "OCCUPIED" },
};

/** Return distinct background, text, and border colors for room readiness states. */
export function getRoomStatusTone(status?: string | null): RoomStatusTone {
  const key = (status || "").toUpperCase();
  return (
    ROOM_STATUS_TONES[key] || {
      bg: COLORS.surfaceSoft,
      fg: COLORS.muted,
      border: COLORS.border,
      label: key || "UNKNOWN",
    }
  );
}

export function installWebButtonCursorFix(): void {
  if (Platform.OS !== "web" || typeof document === "undefined") return;
  const styleId = "azure-oak-button-cursor-fix";
  let style = document.getElementById(styleId) as HTMLStyleElement | null;
  if (!style) {
    style = document.createElement("style");
    style.id = styleId;
    document.head.appendChild(style);
  }
  style.textContent = `
    [tabindex="0"], [tabindex="0"] *,
    [tabindex="-1"], [tabindex="-1"] *,
    [role="button"], [role="button"] *,
    button, button * {
      cursor: pointer !important;
      user-select: none !important;
      -webkit-user-select: none !important;
      -moz-user-select: none !important;
      -ms-user-select: none !important;
    }
    [aria-disabled="true"], [aria-disabled="true"] *,
    button:disabled, button:disabled * {
      cursor: not-allowed !important;
      user-select: none !important;
      -webkit-user-select: none !important;
    }
    input, textarea, [contenteditable="true"] {
      cursor: text !important;
      user-select: text !important;
      -webkit-user-select: text !important;
    }
  `;
}

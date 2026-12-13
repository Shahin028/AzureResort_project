import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Image,
  Platform,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";
import { Ionicons } from "@expo/vector-icons";
import { HousekeepingBoardMfe, StaffBoardTab } from "../mfe-housekeeping/src";
import { COLORS, SERIF_FONT, installWebButtonCursorFix, sharedStyles } from "../shared/theme";
import { TERRACE_VILLA_IMAGE } from "../shared/staysCatalog";
import { WsEvent } from "../shared/types";
import { getApiBaseUrl, getWsUrl, graphqlRequest } from "./src/api";

type StaffRole = "MANAGER" | "HOUSEKEEPING" | "KITCHEN" | "CONCIERGE" | "AMENITIES" | "MAINTENANCE";

interface StaffSession {
  accessToken: string;
  role: StaffRole;
  displayName: string;
  email: string;
  isEmailVerified: boolean;
  verificationCode?: string | null;
}

const SESSION_STORAGE_KEY = "azure_oak_staff_session";
const LEGACY_SESSION_KEY = "sha_villa_staff_session";

function loadSavedStaffSession(): StaffSession | null {
  if (Platform.OS !== "web" || typeof window === "undefined") return null;
  try {
    const raw =
      window.localStorage.getItem(SESSION_STORAGE_KEY) ||
      window.localStorage.getItem(LEGACY_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StaffSession;
    return parsed?.accessToken && parsed?.role ? parsed : null;
  } catch {
    return null;
  }
}

function saveStaffSession(session: StaffSession | null): void {
  if (Platform.OS !== "web" || typeof window === "undefined") return;
  try {
    if (session) {
      window.localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session));
    } else {
      window.localStorage.removeItem(SESSION_STORAGE_KEY);
      window.localStorage.removeItem(LEGACY_SESSION_KEY);
    }
  } catch {
    // Ignore storage quota / privacy errors
  }
}

const ROLE_DEFAULT_TAB: Record<StaffRole, StaffBoardTab> = {
  MANAGER: "HOUSEKEEPING",
  HOUSEKEEPING: "HOUSEKEEPING",
  KITCHEN: "KITCHEN",
  CONCIERGE: "SERVICES",
  MAINTENANCE: "SERVICES",
  AMENITIES: "GAMES_POOL",
};

const STAFF_ROLES: StaffRole[] = [
  "HOUSEKEEPING",
  "KITCHEN",
  "CONCIERGE",
  "MAINTENANCE",
  "AMENITIES",
  "MANAGER",
];

export default function App() {
  const apiBaseUrl = useMemo(() => getApiBaseUrl(), []);
  const [session, setSession] = useState<StaffSession | null>(() => loadSavedStaffSession());

  useEffect(() => {
    installWebButtonCursorFix();
  }, []);

  useEffect(() => {
    saveStaffSession(session);
  }, [session]);
  const [authMode, setAuthMode] = useState<"LOGIN" | "SIGNUP">("LOGIN");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [staffName, setStaffName] = useState("");
  const [signupRole, setSignupRole] = useState<StaffRole>("HOUSEKEEPING");
  const [otpInput, setOtpInput] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  const [activeBoard, setActiveBoard] = useState<StaffBoardTab>("HOUSEKEEPING");
  const [wsConnected, setWsConnected] = useState(false);
  const [lastWsEvent, setLastWsEvent] = useState<WsEvent | null>(null);
  const [toast, setToast] = useState<{ msg: string; tone: "info" | "success" | "error" } | null>(
    null,
  );
  const lastAlertRef = useRef<string>("");

  const onNotify = useCallback(
    (msg: string, tone: "info" | "success" | "error" = "info") => {
      setToast({ msg, tone });
    },
    [],
  );

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 4500);
    return () => clearTimeout(t);
  }, [toast]);

  const gql = useCallback(
    <T = Record<string, unknown>,>(query: string, variables?: Record<string, unknown>) =>
      graphqlRequest<T>(apiBaseUrl, query, variables, session?.accessToken),
    [apiBaseUrl, session?.accessToken],
  );

  const handleStaffLogin = async () => {
    if (!email.trim() || !password) {
      onNotify("Enter staff email and password", "error");
      return;
    }
    setAuthBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Login failed");
      if (data.role === "GUEST") {
        throw new Error("Guest accounts must sign in on the Guest App (:8081).");
      }
      const role = data.role as StaffRole;
      setSession({
        accessToken: data.access_token,
        role,
        displayName: data.display_name,
        email: data.email || email.trim(),
        isEmailVerified: Boolean(data.is_email_verified),
        verificationCode: data.verification_code,
      });
      setActiveBoard(ROLE_DEFAULT_TAB[role] || "HOUSEKEEPING");
      onNotify(`Signed in as ${data.display_name} (${role})`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Login failed", "error");
    } finally {
      setAuthBusy(false);
    }
  };

  const handleStaffSignup = async () => {
    if (!staffName.trim() || !email.trim() || password.length < 6) {
      onNotify("Enter staff name, email, and password (6+ chars)", "error");
      return;
    }
    setAuthBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/auth/register-staff`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          staff_name: staffName.trim(),
          email: email.trim(),
          password,
          role: signupRole,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Staff signup failed");
      const role = data.role as StaffRole;
      setSession({
        accessToken: data.access_token,
        role,
        displayName: data.display_name,
        email: data.email || email.trim(),
        isEmailVerified: Boolean(data.is_email_verified),
        verificationCode: data.verification_code,
      });
      setActiveBoard(ROLE_DEFAULT_TAB[role] || "HOUSEKEEPING");
      onNotify(`Staff account created! Verify email OTP.`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Signup failed", "error");
    } finally {
      setAuthBusy(false);
    }
  };

  const handleVerifyOtp = async () => {
    if (!session) return;
    setAuthBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/auth/verify-account`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: session.email, code: otpInput.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Invalid verification code");
      setSession((prev) =>
        prev ? { ...prev, isEmailVerified: true, verificationCode: null } : prev,
      );
      setOtpInput("");
      onNotify("Staff account verified!", "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Verification failed", "error");
    } finally {
      setAuthBusy(false);
    }
  };

  const handleResendOtp = async () => {
    if (!session) return;
    setAuthBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/auth/resend-code`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: session.email }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not resend OTP");
      setSession((prev) =>
        prev
          ? { ...prev, verificationCode: data.verification_code ?? prev.verificationCode }
          : prev,
      );
      onNotify("A fresh 6-digit verification code has been sent.", "info");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Resend failed", "error");
    } finally {
      setAuthBusy(false);
    }
  };

  const triggerDispatchRank = async () => {
    try {
      const res = await fetch(`${apiBaseUrl}/api/dispatch/rebalance`, {
        method: "POST",
        headers: session?.accessToken
          ? { Authorization: `Bearer ${session.accessToken}` }
          : undefined,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Dispatch failed");
      onNotify(`Dispatch ranked ${data.ranked_count ?? 0} rooms by guest ETA`, "success");
      setLastWsEvent({ type: "housekeeping_priority", ts: Date.now() });
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Dispatch failed", "error");
    }
  };

  useEffect(() => {
    if (!session?.accessToken) return;
    const channels = [
      "staff:housekeeping",
      "staff:kitchen",
      "staff:concierge",
      "amenities:live",
      "alerts:live",
    ];
    const sockets: WebSocket[] = [];
    let closed = false;

    for (const ch of channels) {
      try {
        const ws = new WebSocket(getWsUrl(apiBaseUrl, ch, session.accessToken));
        ws.onopen = () => {
          if (!closed) setWsConnected(true);
        };
        ws.onclose = () => {
          if (!closed) setWsConnected(false);
        };
        ws.onmessage = (ev) => {
          try {
            const payload = JSON.parse(String(ev.data)) as WsEvent;
            if (payload.type === "connected" || payload.type === "pong") return;
            setLastWsEvent(payload);

            if (payload.type === "dining_order_placed") {
              onNotify(
                `New order Room ${String(payload.room_number || "")} -> ${String(payload.assigned_staff_name || "Kitchen")}`,
                "info",
              );
            } else if (payload.type === "service_requested") {
              onNotify(
                `New ${String(payload.category || "service")} Room ${String(payload.room_number || "")} -> ${String(payload.assigned_staff_name || "Staff")}`,
                "info",
              );
            } else if (payload.type === "alert_firing") {
              if (payload.status === "resolved") {
                lastAlertRef.current = "";
                onNotify("Operational alert resolved ✓", "success");
              } else {
                const alertsList = Array.isArray(payload.alerts)
                  ? (payload.alerts as Array<{ annotations?: { summary?: string }; labels?: { alertname?: string } }>)
                  : [];
                const summary = alertsList
                  .map((a) => a.annotations?.summary || a.labels?.alertname)
                  .filter(Boolean)
                  .join(", ");
                const key = summary || "Operational Alert Firing!";
                if (lastAlertRef.current !== key) {
                  lastAlertRef.current = key;
                  onNotify(summary ? `Alert: ${summary}` : "Operational Alert Firing!", "error");
                }
              }
            }
          } catch {
            // Ignore malformed frame
          }
        };
        sockets.push(ws);
      } catch {
        // Ignore
      }
    }

    return () => {
      closed = true;
      sockets.forEach((s) => s.close());
    };
  }, [apiBaseUrl, onNotify, session]);

  if (!session) {
    return (
      <SafeAreaView style={[styles.root, { backgroundColor: COLORS.bg }]}>
        <StatusBar style="dark" />
        <ScrollView contentContainerStyle={sharedStyles.content}>
          <View style={[sharedStyles.card, { padding: 0, overflow: "hidden" }]}>
            <Image
              source={TERRACE_VILLA_IMAGE}
              style={{ width: "100%", height: 150 }}
              resizeMode="cover"
            />
            <View style={{ padding: 18, gap: 4 }}>
              <Text style={sharedStyles.eyebrow}>HOME STAYS • OPERATIONS PORTAL</Text>
              <Text style={sharedStyles.serifDisplay}>Azure & Oak</Text>
              <Text style={sharedStyles.muted}>
                Sign in with your resort staff credentials or register a live shift account.
              </Text>
            </View>
          </View>

          {toast && (
            <View
              style={[
                sharedStyles.card,
                { backgroundColor: toast.tone === "error" ? COLORS.redSoft : COLORS.tealSoft },
              ]}
            >
              <Text style={{ color: toast.tone === "error" ? COLORS.red : COLORS.navy, fontWeight: "700" }}>
                {toast.msg}
              </Text>
            </View>
          )}

          <View style={sharedStyles.rowWrap}>
            {(["LOGIN", "SIGNUP"] as const).map((m) => (
              <Pressable
                key={m}
                onPress={() => setAuthMode(m)}
                style={[
                  sharedStyles.badge,
                  {
                    paddingVertical: 8,
                    paddingHorizontal: 18,
                    backgroundColor: authMode === m ? COLORS.navy : COLORS.card,
                    borderWidth: 1,
                    borderColor: authMode === m ? COLORS.navy : COLORS.border,
                  },
                ]}
              >
                <Text style={[sharedStyles.badgeText, { color: authMode === m ? "#FFF" : COLORS.navy }]}>
                  {m === "LOGIN" ? "Staff Sign In" : "Register Staff"}
                </Text>
              </Pressable>
            ))}
          </View>

          <View style={sharedStyles.card}>
            {authMode === "SIGNUP" && (
              <>
                <Text style={sharedStyles.eyebrow}>STAFF MEMBER</Text>
                <TextInput
                  value={staffName}
                  onChangeText={setStaffName}
                  placeholder="Full Name"
                  placeholderTextColor={COLORS.muted}
                  style={sharedStyles.input}
                />
                <Text style={sharedStyles.eyebrow}>DEPARTMENT ROLE</Text>
                <View style={sharedStyles.rowWrap}>
                  {STAFF_ROLES.map((r) => (
                    <Pressable
                      key={r}
                      onPress={() => setSignupRole(r)}
                      style={[
                        sharedStyles.badge,
                        {
                          backgroundColor: signupRole === r ? COLORS.teal : COLORS.surfaceSoft,
                          borderWidth: 1,
                          borderColor: signupRole === r ? COLORS.teal : COLORS.border,
                        },
                      ]}
                    >
                      <Text style={[sharedStyles.badgeText, { color: signupRole === r ? "#FFF" : COLORS.navy }]}>
                        {r}
                      </Text>
                    </Pressable>
                  ))}
                </View>
              </>
            )}

            <Text style={sharedStyles.eyebrow}>CREDENTIALS</Text>
            <TextInput
              value={email}
              onChangeText={setEmail}
              placeholder="Staff email"
              placeholderTextColor={COLORS.muted}
              autoCapitalize="none"
              keyboardType="email-address"
              style={sharedStyles.input}
            />
            <TextInput
              value={password}
              onChangeText={setPassword}
              placeholder="Password (min 6 chars)"
              placeholderTextColor={COLORS.muted}
              secureTextEntry
              style={sharedStyles.input}
            />

            <Pressable
              disabled={authBusy}
              onPress={() => void (authMode === "LOGIN" ? handleStaffLogin() : handleStaffSignup())}
              style={sharedStyles.btnPrimary}
            >
              <Text style={sharedStyles.btnTextLight}>
                {authBusy
                  ? "Signing in..."
                  : authMode === "LOGIN"
                    ? "Sign In to Staff Ops →"
                    : "Create Staff Account →"}
              </Text>
            </Pressable>
          </View>
        </ScrollView>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.root}>
      <StatusBar style="dark" />

      <View style={styles.header}>
        <View style={styles.headerRow}>
          <View>
            <Text style={styles.brandTitle}>Azure & Oak</Text>
            <Text style={styles.brandSub}>
              STAFF OPS • {session.displayName} • {session.role}
            </Text>
          </View>
          <View style={styles.headerActions}>
            <View
              style={[
                styles.livePill,
                { backgroundColor: wsConnected ? COLORS.greenSoft : COLORS.amberSoft },
              ]}
            >
              <View
                style={[
                  styles.liveDot,
                  { backgroundColor: wsConnected ? COLORS.green : COLORS.amber },
                ]}
              />
              <Text
                style={[
                  styles.liveText,
                  { color: wsConnected ? COLORS.green : COLORS.amber },
                ]}
              >
                {wsConnected ? "LIVE" : "SYNC"}
              </Text>
            </View>
            <Pressable
              onPress={() => void triggerDispatchRank()}
              style={[styles.modeBtn, { backgroundColor: COLORS.teal }]}
            >
              <Text style={styles.modeText}>ETA Rank</Text>
            </Pressable>
            <Pressable
              onPress={() => setSession(null)}
              style={styles.signOutBtn}
            >
              <Text style={styles.signOutText}>Sign Out</Text>
            </Pressable>
          </View>
        </View>
      </View>

      {!session.isEmailVerified && (
        <View style={[styles.toast, { backgroundColor: COLORS.amberSoft, gap: 6 }]}>
          <Text style={{ color: COLORS.amber, fontWeight: "700", fontSize: 12 }}>
            Verify staff email ({session.email}) — Enter 6-digit OTP
            {session.verificationCode ? ` (Local OTP: ${session.verificationCode})` : ""}
          </Text>
          <View style={{ flexDirection: "row", gap: 8 }}>
            <TextInput
              value={otpInput}
              onChangeText={setOtpInput}
              placeholder="6-digit OTP"
              style={[sharedStyles.input, { flex: 1, paddingVertical: 6 }]}
            />
            <Pressable disabled={authBusy} onPress={() => void handleVerifyOtp()} style={sharedStyles.btnPrimary}>
              <Text style={sharedStyles.btnTextLight}>Verify</Text>
            </Pressable>
            <Pressable disabled={authBusy} onPress={() => void handleResendOtp()} style={sharedStyles.btnOutline}>
              <Text style={sharedStyles.btnTextDark}>Resend</Text>
            </Pressable>
          </View>
        </View>
      )}

      {toast && (
        <View
          style={[
            styles.toast,
            {
              backgroundColor:
                toast.tone === "error"
                  ? COLORS.red
                  : toast.tone === "success"
                    ? COLORS.green
                    : COLORS.navy,
            },
          ]}
        >
          <Text style={styles.toastText}>{toast.msg}</Text>
        </View>
      )}

      <View style={styles.body}>
        <HousekeepingBoardMfe
          apiBaseUrl={apiBaseUrl}
          accessToken={session.accessToken}
          graphqlRequest={gql}
          bookingRef=""
          stay={null}
          refreshStay={async () => {}}
          lastWsEvent={lastWsEvent}
          isStaffMode={true}
          onNotify={onNotify}
          activeBoard={activeBoard}
        />
      </View>

      <View style={styles.tabBar}>
        {(
          [
            { key: "HOUSEKEEPING", label: "Rooms", icon: "bed-outline" },
            { key: "KITCHEN", label: "Kitchen & Bar", icon: "fast-food-outline" },
            { key: "SERVICES", label: "Towels & Fix", icon: "construct-outline" },
            { key: "GAMES_POOL", label: "Games & Pool", icon: "tennisball-outline" },
          ] as const
        ).map((tab) => {
          const active = activeBoard === tab.key;
          return (
            <Pressable
              key={tab.key}
              onPress={() => setActiveBoard(tab.key)}
              style={styles.tabItem}
            >
              <Ionicons
                name={tab.icon}
                size={21}
                color={active ? COLORS.navy : COLORS.muted}
              />
              <Text style={[styles.tabLabel, active && { color: COLORS.navy, fontWeight: "700" }]}>
                {tab.label}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  header: {
    backgroundColor: COLORS.card,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
    paddingHorizontal: 18,
    paddingTop: 12,
    paddingBottom: 12,
  },
  headerRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
    maxWidth: 720,
    width: "100%",
    alignSelf: "center",
  },
  brandTitle: {
    color: COLORS.navy,
    fontFamily: SERIF_FONT,
    fontSize: 20,
    fontWeight: "600",
  },
  brandSub: {
    color: COLORS.muted,
    fontSize: 11,
    fontWeight: "600",
    letterSpacing: 0.5,
  },
  headerActions: { flexDirection: "row", alignItems: "center", gap: 6 },
  livePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    paddingHorizontal: 9,
    paddingVertical: 5,
    borderRadius: 999,
  },
  liveDot: { width: 7, height: 7, borderRadius: 4 },
  liveText: { fontSize: 11, fontWeight: "700" },
  modeBtn: { paddingHorizontal: 11, paddingVertical: 6, borderRadius: 999 },
  modeText: { color: "#FFF", fontSize: 11, fontWeight: "700" },
  signOutBtn: {
    paddingHorizontal: 11,
    paddingVertical: 6,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.bg,
  },
  signOutText: { color: COLORS.navy, fontSize: 11, fontWeight: "700" },
  toast: { paddingHorizontal: 16, paddingVertical: 10 },
  toastText: { color: "#FFF", fontWeight: "700", fontSize: 13, textAlign: "center" },
  body: { flex: 1, backgroundColor: COLORS.bg },
  tabBar: {
    flexDirection: "row",
    backgroundColor: COLORS.card,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
    paddingVertical: 10,
  },
  tabItem: { flex: 1, alignItems: "center", gap: 4 },
  tabLabel: { fontSize: 11, color: COLORS.muted, fontWeight: "600" },
});

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Image,
  ImageBackground,
  Platform,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import * as DocumentPicker from "expo-document-picker";
import { StatusBar } from "expo-status-bar";
import { Ionicons } from "@expo/vector-icons";
import { CheckoutMfe, GuestStayMfe } from "../mfe-guest/src";
import { ServiceConciergeMfe } from "../mfe-service/src";
import { AmenitiesDiningMfe } from "../mfe-amenities/src";
import { COLORS, SERIF_FONT, formatMoney, installWebButtonCursorFix, sharedStyles } from "../shared/theme";
import { ChatbotPopup } from "./src/ChatbotPopup";
import {
  CURATED_STAYS,
  CuratedStayOption,
  HERO_VILLA_IMAGE,
  TERRACE_VILLA_IMAGE,
  stayOptionForRoomType,
} from "../shared/staysCatalog";
import { StayData, WsEvent } from "../shared/types";
import { getApiBaseUrl, getWsUrl, graphqlRequest } from "./src/api";

type GuestTabKey = "explore" | "guest" | "service" | "amenities" | "checkout" | "about";
type ExploreStep = "LIST" | "ROOM_PICKER" | "VERIFY_BOOK";

interface AuthSession {
  accessToken: string;
  email: string;
  displayName: string;
  bookingRef?: string | null;
  isEmailVerified: boolean;
  idVerificationStatus?: string;
  verificationCode?: string | null;
}

interface RoomAvailabilityItem {
  id: string;
  room_number: string;
  floor: number;
  room_type: string;
  status: string;
  available: boolean;
  unavailable_reason?: string | null;
  base_nightly_rate_cents?: number;
  extra_guest_rate_cents?: number;
  nightly_rate_cents: number;
  max_guests: number;
}

const DOC_TYPES = ["PASSPORT", "DRIVERS_LICENSE", "NATIONAL_ID"] as const;

const SESSION_STORAGE_KEY = "azure_oak_guest_session";
const LEGACY_SESSION_KEY = "sha_villa_guest_session";

function isoDateOffset(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function loadSavedSession(): AuthSession | null {
  if (Platform.OS !== "web" || typeof window === "undefined") return null;
  try {
    const raw =
      window.localStorage.getItem(SESSION_STORAGE_KEY) ||
      window.localStorage.getItem(LEGACY_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as AuthSession;
    return parsed?.accessToken ? parsed : null;
  } catch {
    return null;
  }
}

function saveSession(session: AuthSession | null): void {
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

const STAY_QUERY = `
  query($bookingRef: String!) {
    myStay(bookingRef: $bookingRef) {
      bookingId
      bookingRef
      status
      checkedIn
      checkedOut
      etaAt
      checkOutAt
      digitalKeyToken
      digitalKeyExpiresAt
      folioTotalCents
      paidCents
      balanceDueCents
      folioItems { id description category amountCents pmsSynced createdAt }
      payments { id amountCents method status receiptRef createdAt }
      guest { id fullName email phone idVerificationStatus loyaltyTier }
      room { id roomNumber floor roomType status updatedAt }
    }
  }
`;

export default function App() {
  const apiBaseUrl = useMemo(() => getApiBaseUrl(), []);
  const [session, setSession] = useState<AuthSession | null>(() => loadSavedSession());

  useEffect(() => {
    installWebButtonCursorFix();
  }, []);

  useEffect(() => {
    saveSession(session);
  }, [session]);

  const [showWelcome, setShowWelcome] = useState(true);
  const [welcomeSeconds, setWelcomeSeconds] = useState(5);
  const [welcomePaused, setWelcomePaused] = useState(false);
  const [authMode, setAuthMode] = useState<"LOGIN" | "SIGNUP">("LOGIN");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [otpInput, setOtpInput] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  // Auto-divert unauthenticated visitors from Welcome splash to Sign In after 5s
  useEffect(() => {
    if (session || !showWelcome || welcomePaused) return;
    if (welcomeSeconds <= 0) {
      setShowWelcome(false);
      return;
    }
    const timer = setTimeout(() => setWelcomeSeconds((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [session, showWelcome, welcomePaused, welcomeSeconds]);

  // Post-login/signup tab: Explore if no reservation yet, Stay & Key if already booked
  const [activeTab, setActiveTab] = useState<GuestTabKey>(() =>
    loadSavedSession()?.bookingRef ? "guest" : "explore",
  );

  // Explore & Reservation Flow State
  const [exploreStep, setExploreStep] = useState<ExploreStep>("LIST");
  const [selectedCategory, setSelectedCategory] = useState<string>("ALL");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedStay, setSelectedStay] = useState<CuratedStayOption>(CURATED_STAYS[0]);
  const [checkInDate, setCheckInDate] = useState<string>(() => isoDateOffset(0));
  const [checkOutDate, setCheckOutDate] = useState<string>(() => isoDateOffset(2));
  const [guestCount, setGuestCount] = useState<number>(2);
  const [availableRooms, setAvailableRooms] = useState<RoomAvailabilityItem[]>([]);
  const [roomsLoading, setRoomsLoading] = useState(false);
  const [roomsError, setRoomsError] = useState<string | null>(null);
  const [selectedRoom, setSelectedRoom] = useState<RoomAvailabilityItem | null>(null);
  const [nightsCount, setNightsCount] = useState<number>(2);
  const [docType, setDocType] = useState<string>("PASSPORT");
  const [bookingBusy, setBookingBusy] = useState(false);

  const [stay, setStay] = useState<StayData | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [lastWsEvent, setLastWsEvent] = useState<WsEvent | null>(null);
  const [toast, setToast] = useState<{ msg: string; tone: "info" | "success" | "error" } | null>(
    null,
  );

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

  const refreshStay = useCallback(async () => {
    if (!session?.bookingRef || !session?.accessToken) return;
    try {
      const data = await gql<{ myStay: StayData | null }>(STAY_QUERY, {
        bookingRef: session.bookingRef,
      });
      setStay(data.myStay);
      if (data.myStay?.guest?.idVerificationStatus) {
        setSession((prev) =>
          prev
            ? { ...prev, idVerificationStatus: data.myStay!.guest.idVerificationStatus }
            : prev,
        );
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "BFF unreachable";
      if (/authentication|expired|missing bearer/i.test(msg)) {
        setSession(null);
        setStay(null);
        onNotify("Session expired. Please sign in again.", "error");
        return;
      }
      onNotify(`BFF unreachable: ${msg}`, "error");
    }
  }, [gql, onNotify, session?.accessToken, session?.bookingRef]);

  useEffect(() => {
    void refreshStay();
  }, [refreshStay]);

  const loadAvailability = useCallback(
    async (roomType: string, inDate: string, outDate: string, members = guestCount) => {
      if (!session?.accessToken) return;
      setRoomsLoading(true);
      setRoomsError(null);
      try {
        const qs = new URLSearchParams({
          check_in_date: inDate,
          check_out_date: outDate,
          room_type: roomType,
          guests_count: String(members),
        });
        const res = await fetch(`${apiBaseUrl}/api/bookings/rooms/availability?${qs.toString()}`, {
          cache: "no-store",
          headers: { Authorization: `Bearer ${session.accessToken}` },
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Could not check room availability");
        const list = (data.rooms || []) as RoomAvailabilityItem[];
        setAvailableRooms(list);
        setNightsCount(Number(data.nights || 1));
        setSelectedRoom((prev) => {
          if (prev) {
            const match = list.find((r) => r.id === prev.id && r.available);
            if (match) return match;
          }
          return null;
        });
      } catch (err) {
        setAvailableRooms([]);
        setRoomsError(err instanceof Error ? err.message : "Failed checking availability");
      } finally {
        setRoomsLoading(false);
      }
    },
    [apiBaseUrl, guestCount, session?.accessToken],
  );

  useEffect(() => {
    if (session?.accessToken && activeTab === "explore" && exploreStep === "ROOM_PICKER") {
      void loadAvailability(selectedStay.roomType, checkInDate, checkOutDate, guestCount);
    }
  }, [
    activeTab,
    checkInDate,
    checkOutDate,
    exploreStep,
    guestCount,
    loadAvailability,
    selectedStay.roomType,
    session?.accessToken,
  ]);

  // Live guest WebSocket subscription: transitions DIRTY -> CLEANING -> CLEAN & activates Digital Key live
  useEffect(() => {
    if (!stay?.bookingId || !session?.accessToken) return;
    const channels = [`guest:${stay.bookingId}`];
    if (activeTab === "amenities") channels.push("amenities:live");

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

            if (payload.type === "room_status_changed" && payload.status) {
              const nextStatus = String(payload.status);
              setStay((prev) =>
                prev
                  ? {
                      ...prev,
                      room: {
                        ...prev.room,
                        status: nextStatus,
                        updatedAt: String(payload.updated_at || new Date().toISOString()),
                      },
                    }
                  : prev,
              );
              const label =
                nextStatus === "DIRTY"
                  ? "preparing for arrival"
                  : nextStatus === "PRE_CHECK" || nextStatus === "LIGHT_CLEANING"
                    ? "undergoing pre-arrival check & refresh"
                    : nextStatus === "CLEANING"
                      ? "currently cleaning"
                      : nextStatus === "CLEAN"
                        ? "cleaned"
                        : nextStatus === "OCCUPIED"
                          ? "occupied — welcome to your stay!"
                          : nextStatus;
              onNotify(`Room ${String(payload.room_number || "")} is ${label}`, "info");
              void refreshStay();
            } else if (payload.type === "key_issued" && payload.token) {
              setStay((prev) =>
                prev
                  ? {
                      ...prev,
                      checkedIn: true,
                      digitalKeyToken: String(payload.token),
                      digitalKeyExpiresAt: payload.expires_at
                        ? String(payload.expires_at)
                        : prev.digitalKeyExpiresAt,
                      room: {
                        ...prev.room,
                        status: prev.room.status === "OCCUPIED" ? "OCCUPIED" : "CLEAN",
                      },
                    }
                  : prev,
              );
              onNotify(
                `Room ${String(payload.room_number || "")} cleaned! Your private Digital Key is active — you can unlock the door now.`,
                "success",
              );
              void refreshStay();
            } else if (payload.type === "billing_paid") {
              onNotify("Payment confirmed! Folio updated.", "success");
              void refreshStay();
            } else if (payload.type === "amenity_reminder") {
              onNotify(
                `Reminder: ${String(payload.facility_name || "Amenity")} starts soon!`,
                "info",
              );
            }
          } catch {
            // Ignore malformed frame
          }
        };
        sockets.push(ws);
      } catch {
        // Ignore WS connection error
      }
    }

    return () => {
      closed = true;
      sockets.forEach((s) => s.close());
    };
  }, [activeTab, apiBaseUrl, onNotify, refreshStay, session?.accessToken, stay?.bookingId]);

  const handleLogin = async () => {
    if (!email.trim() || !password) {
      onNotify("Enter email and password", "error");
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
      if (data.role !== "GUEST") {
        throw new Error("Please use the Staff App (:8082) for staff accounts.");
      }
      setSession({
        accessToken: data.access_token,
        email: data.email || email.trim(),
        displayName: data.display_name,
        bookingRef: data.booking_ref || null,
        isEmailVerified: Boolean(data.is_email_verified),
        idVerificationStatus: data.id_verification_status || "PENDING",
        verificationCode: data.verification_code,
      });
      setActiveTab(data.booking_ref ? "guest" : "explore");
      setExploreStep("LIST");
      onNotify(
        data.booking_ref
          ? `Welcome back, ${data.display_name}!`
          : `Welcome, ${data.display_name}! Explore stays and choose an available room.`,
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Login failed", "error");
    } finally {
      setAuthBusy(false);
    }
  };

  const handleSignup = async () => {
    if (!fullName.trim() || !email.trim() || password.length < 6) {
      onNotify("Enter full name, email, and password (6+ chars)", "error");
      return;
    }
    setAuthBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/auth/register-guest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: fullName.trim(),
          email: email.trim(),
          phone: phone.trim(),
          password,
          create_booking: false,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Signup failed");
      setSession({
        accessToken: data.access_token,
        email: data.email || email.trim(),
        displayName: data.display_name,
        bookingRef: null,
        isEmailVerified: Boolean(data.is_email_verified),
        idVerificationStatus: data.id_verification_status || "PENDING",
        verificationCode: data.verification_code,
      });
      setStay(null);
      setActiveTab("explore");
      setExploreStep("LIST");
      onNotify("Account created! Now explore stays, select a free room & dates, and verify ID.", "success");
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
      onNotify("Email OTP verified!", "success");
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

  const handlePreBookingIdUpload = async () => {
    if (!session) return;
    try {
      const picked = await DocumentPicker.getDocumentAsync({
        type: ["image/*", "application/pdf"],
        copyToCacheDirectory: true,
      });
      if (picked.canceled || !picked.assets?.length) return;

      setBookingBusy(true);
      const asset = picked.assets[0];
      const form = new FormData();
      form.append("document_type", docType);
      if (Platform.OS === "web" && asset.file) {
        form.append("file", asset.file, asset.name || "guest-id.png");
      } else {
        form.append(
          "file",
          {
            uri: asset.uri,
            name: asset.name || "guest-id.jpg",
            type: asset.mimeType || "image/jpeg",
          } as unknown as Blob,
        );
      }

      const res = await fetch(`${apiBaseUrl}/api/checkin/guest/upload-id`, {
        method: "POST",
        headers: { Authorization: `Bearer ${session.accessToken}` },
        body: form,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "ID verification failed");
      setSession((prev) =>
        prev ? { ...prev, idVerificationStatus: data.id_verification_status || "ID_VERIFIED" } : prev,
      );
      onNotify("Government ID encrypted & verified! Ready to confirm your room booking.", "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "ID upload failed", "error");
    } finally {
      setBookingBusy(false);
    }
  };

  const handleConfirmRoomBooking = async () => {
    if (!session || !selectedRoom) return;
    if (session.idVerificationStatus !== "ID_VERIFIED") {
      onNotify("Please complete Government ID verification above before booking.", "error");
      return;
    }
    setBookingBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/bookings/reserve`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.accessToken}`,
        },
        body: JSON.stringify({
          room_id: selectedRoom.id,
          check_in_date: checkInDate,
          check_out_date: checkOutDate,
          guests_count: guestCount,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not reserve room");

      setSession((prev) =>
        prev
          ? {
              ...prev,
              accessToken: data.access_token,
              bookingRef: data.booking_ref,
              idVerificationStatus: data.id_verification_status || prev.idVerificationStatus,
            }
          : prev,
      );
      setActiveTab("guest");
      setExploreStep("LIST");
      onNotify(
        `Booked Room ${data.room_number} (${data.booking_ref})! Cleaning instructions dispatched to staff — your key activates once cleaned.`,
        "success",
      );
      } catch (err) {
      onNotify(err instanceof Error ? err.message : "Reservation failed", "error");
      void loadAvailability(selectedStay.roomType, checkInDate, checkOutDate, guestCount);
    } finally {
      setBookingBusy(false);
    }
  };

  // STEP 0: Unauthenticated Welcome Landing with full-bleed Resort Backdrop -> diverts to Sign In
  if (!session && showWelcome) {
    const progressPct = Math.min(100, Math.max(0, ((5 - welcomeSeconds) / 5) * 100));
    return (
      <SafeAreaView style={styles.root}>
        <StatusBar style="light" />
        <ImageBackground source={HERO_VILLA_IMAGE} resizeMode="cover" style={styles.welcomeBg}>
          <View style={styles.welcomeScrim}>
            <ScrollView contentContainerStyle={styles.welcomeScroll}>
              <View style={styles.welcomeTopBar}>
                <View style={styles.welcomeBrandPill}>
                  <Ionicons name="sparkles" size={14} color="#7CE0D8" />
                  <Text style={styles.welcomeBrandPillText}>AZURE & OAK HOME STAYS</Text>
                </View>
                <View style={styles.welcomeBrandPill}>
                  <Ionicons name="location-outline" size={14} color="#FFFFFF" />
                  <Text style={styles.welcomeBrandPillText}>KOVALAM BAY, KERALA</Text>
                </View>
              </View>

              <View style={styles.welcomeGlassCard}>
                <Text style={styles.welcomeEyebrow}>WELCOME TO YOUR COASTAL SANCTUARY</Text>
                <Text style={styles.welcomeTitle}>
                  Sunlit Oak,{"\n"}Endless Arabian Sea.
                </Text>
                <Text style={styles.welcomeSubtitle}>
                  Welcome to Azure & Oak Home Stays. Discover 20 private studios, veranda deluxe rooms, oceanfront suites & infinity villas — starting from ₹4,500 / night with instant digital room keys.
                </Text>

                <View style={sharedStyles.rowWrap}>
                  {(
                    [
                      { icon: "bed-outline", label: "20 Residences" },
                      { icon: "key-outline", label: "Smart Digital Key" },
                      { icon: "restaurant-outline", label: "Coastal Dining" },
                      { icon: "chatbubble-ellipses-outline", label: "24/7 AI Concierge" },
                    ] as const
                  ).map((feat) => (
                    <View key={feat.label} style={styles.welcomeFeatPill}>
                      <Ionicons name={feat.icon} size={13} color="#7CE0D8" />
                      <Text style={{ color: "#FFFFFF", fontSize: 12, fontWeight: "600" }}>
                        {feat.label}
                      </Text>
                    </View>
                  ))}
                </View>

                <View style={styles.welcomeDivider} />

                <View style={{ gap: 10 }}>
                  <View style={sharedStyles.rowBetween}>
                    <Text style={{ color: "#C8DCEB", fontSize: 12, fontWeight: "600" }}>
                      {welcomePaused
                        ? "Paused on Welcome view"
                        : `Proceeding to Sign In in ${welcomeSeconds}s...`}
                    </Text>
                    <Pressable onPress={() => setWelcomePaused((p) => !p)}>
                      <Text style={{ color: "#7CE0D8", fontSize: 12, fontWeight: "700" }}>
                        {welcomePaused ? "Resume" : "Stay Here"}
                      </Text>
                    </Pressable>
                  </View>
                  <View style={styles.welcomeProgressTrack}>
                    <View
                      style={[
                        styles.welcomeProgressFill,
                        { width: `${progressPct}%` },
                      ]}
                    />
                  </View>
                </View>

                <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 10, marginTop: 4 }}>
                  <Pressable
                    onPress={() => {
                      setAuthMode("LOGIN");
                      setShowWelcome(false);
                    }}
                    style={[sharedStyles.btnTeal, styles.pillRowBtn, { flex: 1, minWidth: 165 }]}
                  >
                    <Text style={sharedStyles.btnTextLight}>Continue to Sign In</Text>
                    <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />
                  </Pressable>
                  <Pressable
                    onPress={() => {
                      setAuthMode("SIGNUP");
                      setShowWelcome(false);
                    }}
                    style={[styles.welcomeOutlineBtn, styles.pillRowBtn, { flex: 1, minWidth: 165 }]}
                  >
                    <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 13 }}>
                      Create Guest Account
                    </Text>
                  </Pressable>
                </View>
              </View>
            </ScrollView>
          </View>
        </ImageBackground>
      </SafeAreaView>
    );
  }

  // STEP 1: Unauthenticated -> Sign In or Create Account over Resort Backdrop
  if (!session) {
    return (
      <SafeAreaView style={styles.root}>
        <StatusBar style="light" />
        <ImageBackground source={TERRACE_VILLA_IMAGE} resizeMode="cover" style={styles.welcomeBg}>
          <View style={styles.authBackdropScrim}>
            <ScrollView contentContainerStyle={styles.unauthScrollContent}>
              <View style={[sharedStyles.card, { backgroundColor: "rgba(255,255,255,0.96)", gap: 12 }]}>
                <View style={sharedStyles.rowBetween}>
                  <Text style={sharedStyles.eyebrow}>AZURE & OAK HOME STAYS • GUEST ACCESS</Text>
                  <Pressable
                    onPress={() => {
                      setWelcomeSeconds(5);
                      setWelcomePaused(true);
                      setShowWelcome(true);
                    }}
                  >
                    <Text style={{ fontSize: 12, fontWeight: "700", color: COLORS.teal }}>
                      ← Welcome
                    </Text>
                  </Pressable>
                </View>
                <Text style={sharedStyles.serifDisplay}>Welcome Back</Text>
                <Text style={sharedStyles.muted}>
                  Sign in or create your guest account, then explore stays, choose an available room & dates, verify your ID, and unlock your door live.
                </Text>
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
                {(["LOGIN", "SIGNUP"] as const).map((m) => {
                  const active = authMode === m;
                  return (
                    <Pressable
                      key={m}
                      onPress={() => setAuthMode(m)}
                      style={[
                        sharedStyles.badge,
                        {
                          paddingVertical: 9,
                          paddingHorizontal: 20,
                          backgroundColor: active ? COLORS.teal : "rgba(255,255,255,0.94)",
                          borderWidth: 1,
                          borderColor: active ? COLORS.teal : COLORS.border,
                        },
                      ]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#FFF" : COLORS.navy }}>
                        {m === "LOGIN" ? "Sign In" : "Create Account"}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <View style={[sharedStyles.card, { backgroundColor: "rgba(255,255,255,0.97)" }]}>
                {authMode === "SIGNUP" && (
                  <>
                    <Text style={sharedStyles.eyebrow}>YOUR DETAILS</Text>
                    <TextInput
                      value={fullName}
                      onChangeText={setFullName}
                      placeholder="Full Name"
                      placeholderTextColor={COLORS.muted}
                      style={sharedStyles.input}
                    />
                    <TextInput
                      value={phone}
                      onChangeText={setPhone}
                      placeholder="Phone (+91 98765 43210)"
                      placeholderTextColor={COLORS.muted}
                      style={sharedStyles.input}
                    />
                  </>
                )}

                <Text style={sharedStyles.eyebrow}>ACCOUNT CREDENTIALS</Text>
                <TextInput
                  value={email}
                  onChangeText={setEmail}
                  placeholder="Email address"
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
                  onPress={() => void (authMode === "LOGIN" ? handleLogin() : handleSignup())}
                  style={[sharedStyles.btnPrimary, styles.pillRowBtn]}
                >
                  {authBusy ? (
                    <ActivityIndicator size="small" color="#FFFFFF" />
                  ) : (
                    <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />
                  )}
                  <Text style={sharedStyles.btnTextLight}>
                    {authBusy
                      ? "Signing in..."
                      : authMode === "LOGIN"
                        ? "Sign In & Continue"
                        : "Create Account & Explore Stays"}
                  </Text>
                </Pressable>
              </View>
            </ScrollView>
          </View>
        </ImageBackground>
      </SafeAreaView>
    );
  }

  const mfeProps = {
    apiBaseUrl,
    accessToken: session.accessToken,
    graphqlRequest: gql,
    bookingRef: session.bookingRef || "",
    stay,
    refreshStay,
    lastWsEvent,
    isStaffMode: false,
    onNotify,
  };

  const filteredCatalog = CURATED_STAYS.filter((item) => {
    const catOk = selectedCategory === "ALL" || item.roomType === selectedCategory;
    const q = searchQuery.trim().toLowerCase();
    const qOk =
      !q ||
      item.title.toLowerCase().includes(q) ||
      item.location.toLowerCase().includes(q) ||
      item.roomType.toLowerCase().includes(q);
    return catOk && qOk;
  });

  const renderExploreTab = () => {
    if (exploreStep === "ROOM_PICKER") {
      return (
        <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
          <View style={sharedStyles.rowBetween}>
            <Pressable
              onPress={() => setExploreStep("LIST")}
              style={[sharedStyles.btnOutline, styles.pillRowBtn, { paddingVertical: 8 }]}
            >
              <Ionicons name="arrow-back" size={16} color={COLORS.navy} />
              <Text style={sharedStyles.btnTextDark}>All Stays</Text>
            </Pressable>
            <Text style={sharedStyles.eyebrow}>STEP 2 • SELECT DATES & FREE ROOM</Text>
          </View>

          <View style={[sharedStyles.card, { padding: 0, overflow: "hidden" }]}>
            <Image
              source={selectedStay.image}
              style={{ width: "100%", height: 210 }}
              resizeMode="cover"
            />
            <View style={{ padding: 18, gap: 10 }}>
              <Text style={sharedStyles.eyebrow}>{selectedStay.eyebrow}</Text>
              <Text style={styles.detailTitle}>{selectedStay.title}</Text>
              <Text style={sharedStyles.muted}>{selectedStay.description}</Text>
              <View style={styles.highlightRow}>
                {selectedStay.highlights.map((h) => (
                  <View key={h.label} style={styles.highlightItem}>
                    <View style={styles.highlightIconBox}>
                      <Ionicons
                        name={h.icon as keyof typeof Ionicons.glyphMap}
                        size={17}
                        color={COLORS.navy}
                      />
                    </View>
                    <Text style={{ fontSize: 11, color: COLORS.muted, fontWeight: "600" }}>
                      {h.label}
                    </Text>
                  </View>
                ))}
              </View>
            </View>
          </View>

          {/* Dates Needed */}
          <View style={sharedStyles.card}>
            <Text style={sharedStyles.eyebrow}>CHECK-IN & CHECK-OUT DATES</Text>
            <View style={{ flexDirection: "row", gap: 10 }}>
              <View style={{ flex: 1, gap: 4 }}>
                <Text style={sharedStyles.muted}>Check-In (YYYY-MM-DD)</Text>
                <TextInput
                  value={checkInDate}
                  onChangeText={setCheckInDate}
                  placeholder="YYYY-MM-DD"
                  style={sharedStyles.input}
                />
              </View>
              <View style={{ flex: 1, gap: 4 }}>
                <Text style={sharedStyles.muted}>Check-Out (YYYY-MM-DD)</Text>
                <TextInput
                  value={checkOutDate}
                  onChangeText={setCheckOutDate}
                  placeholder="YYYY-MM-DD"
                  style={sharedStyles.input}
                />
              </View>
            </View>
            <View style={sharedStyles.rowWrap}>
              {[
                { label: "Today (2 nights)", inD: isoDateOffset(0), outD: isoDateOffset(2) },
                { label: "Tomorrow (2 nights)", inD: isoDateOffset(1), outD: isoDateOffset(3) },
                { label: "Next Week (3 nights)", inD: isoDateOffset(5), outD: isoDateOffset(8) },
              ].map((preset) => (
                <Pressable
                  key={preset.label}
                  onPress={() => {
                    setCheckInDate(preset.inD);
                    setCheckOutDate(preset.outD);
                  }}
                  style={[
                    sharedStyles.badge,
                    {
                      backgroundColor:
                        checkInDate === preset.inD && checkOutDate === preset.outD
                          ? COLORS.navy
                          : COLORS.surfaceSoft,
                      borderWidth: 1,
                      borderColor: COLORS.border,
                    },
                  ]}
                >
                  <Text
                    style={{
                      fontSize: 11,
                      fontWeight: "600",
                      color:
                        checkInDate === preset.inD && checkOutDate === preset.outD
                          ? "#FFF"
                          : COLORS.navy,
                    }}
                  >
                    {preset.label}
                  </Text>
                </Pressable>
              ))}
            </View>
          </View>

          {/* Guests / Members Capacity Picker */}
          <View style={sharedStyles.card}>
            <View style={sharedStyles.rowBetween}>
              <View style={{ flex: 1 }}>
                <Text style={sharedStyles.eyebrow}>GUESTS / MEMBERS</Text>
                <Text style={sharedStyles.subheading}>How Many Members?</Text>
                <Text style={sharedStyles.muted}>
                  Max {selectedStay.maxGuests} guests in {selectedStay.roomType} (Suite allows 4, Villa allows 6) • Rate updates per member
                </Text>
              </View>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                <Pressable
                  onPress={() => setGuestCount((n) => Math.max(1, n - 1))}
                  style={[sharedStyles.btnOutline, { paddingHorizontal: 14, paddingVertical: 8 }]}
                >
                  <Text style={sharedStyles.btnTextDark}>−</Text>
                </Pressable>
                <Text style={{ fontFamily: SERIF_FONT, fontSize: 20, fontWeight: "700", color: COLORS.navy, minWidth: 24, textAlign: "center" }}>
                  {guestCount}
                </Text>
                <Pressable
                  onPress={() => setGuestCount((n) => Math.min(6, n + 1))}
                  style={[sharedStyles.btnOutline, { paddingHorizontal: 14, paddingVertical: 8 }]}
                >
                  <Text style={sharedStyles.btnTextDark}>+</Text>
                </Pressable>
              </View>
            </View>
            {guestCount > selectedStay.maxGuests && (
              <View style={[sharedStyles.softPanel, { backgroundColor: COLORS.amberSoft }]}>
                <Text style={{ fontSize: 12, fontWeight: "600", color: COLORS.amber }}>
                  {guestCount} guests exceeds {selectedStay.title} capacity (max {selectedStay.maxGuests}). Reduce guest count or go back to pick Seaside Terrace Suite (max 4) or Caldera Ocean Villa (max 6).
                </Text>
              </View>
            )}
          </View>

          {/* Available Rooms Grid (booked/occupied rooms locked) */}
          <View style={sharedStyles.card}>
            <View style={sharedStyles.rowBetween}>
              <View>
                <Text style={sharedStyles.eyebrow}>
                  LIVE ROOM INVENTORY ({selectedStay.roomType} • MAX {selectedStay.maxGuests} GUESTS)
                </Text>
                <Text style={sharedStyles.subheading}>Select an Available Room</Text>
              </View>
              <Pressable
                onPress={() => void loadAvailability(selectedStay.roomType, checkInDate, checkOutDate, guestCount)}
              >
                <Text style={{ color: COLORS.teal, fontWeight: "700", fontSize: 12 }}>Refresh</Text>
              </Pressable>
            </View>

            {roomsLoading ? (
              <ActivityIndicator size="small" color={COLORS.navy} />
            ) : roomsError ? (
              <Text style={{ color: COLORS.red, fontWeight: "600" }}>{roomsError}</Text>
            ) : (
              <View style={{ gap: 10 }}>
                {availableRooms.map((rm) => {
                  const isPicked = selectedRoom?.id === rm.id;
                  return (
                    <Pressable
                      key={rm.id}
                      disabled={!rm.available}
                      onPress={() => setSelectedRoom(rm)}
                      style={[
                        styles.roomOptionCard,
                        {
                          backgroundColor: isPicked
                            ? COLORS.navy
                            : rm.available
                              ? COLORS.card
                              : COLORS.surfaceSoft,
                          borderColor: isPicked ? COLORS.navy : COLORS.border,
                          opacity: rm.available ? 1 : 0.62,
                        },
                      ]}
                    >
                      <View style={{ flex: 1, gap: 2 }}>
                        <Text
                          style={{
                            fontFamily: SERIF_FONT,
                            fontSize: 17,
                            fontWeight: "600",
                            color: isPicked ? "#FFFFFF" : COLORS.navy,
                          }}
                        >
                          Room {rm.room_number} • Floor {rm.floor}
                        </Text>
                        <Text
                          style={{
                            fontSize: 12,
                            color: isPicked
                              ? "#D1DCE6"
                              : rm.available
                                ? COLORS.green
                                : COLORS.red,
                            fontWeight: "600",
                          }}
                        >
                          {rm.available
                            ? `Available • ${formatMoney(rm.nightly_rate_cents)} / night (${guestCount} ${guestCount === 1 ? "member" : "members"})`
                            : `Unavailable — ${rm.unavailable_reason || "Currently occupied"}`}
                        </Text>
                      </View>
                      <View
                        style={[
                          sharedStyles.badge,
                          {
                            backgroundColor: isPicked
                              ? "rgba(255,255,255,0.2)"
                              : rm.available
                                ? COLORS.greenSoft
                                : COLORS.redSoft,
                          },
                        ]}
                      >
                        <Text
                          style={{
                            fontSize: 11,
                            fontWeight: "700",
                            color: isPicked ? "#FFFFFF" : rm.available ? COLORS.green : COLORS.red,
                          }}
                        >
                          {isPicked ? "Selected ✓" : rm.available ? "Select" : "Locked"}
                        </Text>
                      </View>
                    </Pressable>
                  );
                })}
              </View>
            )}

            <Pressable
              disabled={!selectedRoom}
              onPress={() => setExploreStep("VERIFY_BOOK")}
              style={[
                sharedStyles.btnPrimary,
                styles.pillRowBtn,
                { opacity: selectedRoom ? 1 : 0.45 },
              ]}
            >
              <Text style={sharedStyles.btnTextLight}>
                {selectedRoom
                  ? `Continue with Room ${selectedRoom.room_number}`
                  : "Pick an Available Room Above"}
              </Text>
              <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />
            </Pressable>
          </View>
        </ScrollView>
      );
    }

    if (exploreStep === "VERIFY_BOOK" && selectedRoom) {
      const baseNightly = selectedRoom.base_nightly_rate_cents ?? selectedRoom.nightly_rate_cents;
      const extraNightly = selectedRoom.extra_guest_rate_cents ?? 0;
      const extraGuests = Math.max(0, guestCount - 1);
      const baseTotalCents = baseNightly * nightsCount;
      const extraTotalCents = extraGuests * extraNightly * nightsCount;
      const totalCents = selectedRoom.nightly_rate_cents * nightsCount;
      const isIdVerified = session.idVerificationStatus === "ID_VERIFIED";

      return (
        <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
          <View style={sharedStyles.rowBetween}>
            <Pressable
              onPress={() => setExploreStep("ROOM_PICKER")}
              style={[sharedStyles.btnOutline, styles.pillRowBtn, { paddingVertical: 8 }]}
            >
              <Ionicons name="arrow-back" size={16} color={COLORS.navy} />
              <Text style={sharedStyles.btnTextDark}>Change Room / Dates</Text>
            </Pressable>
            <Text style={sharedStyles.eyebrow}>STEP 3 • VERIFY & BOOK</Text>
          </View>

          <Text style={sharedStyles.serifDisplay}>Booking Summary</Text>

          <View style={sharedStyles.card}>
            <View style={{ flexDirection: "row", gap: 12, alignItems: "center" }}>
              <Image
                source={selectedStay.image}
                style={{ width: 68, height: 68, borderRadius: 12 }}
                resizeMode="cover"
              />
              <View style={{ flex: 1 }}>
                <Text style={sharedStyles.heading}>{selectedStay.title}</Text>
                <Text style={sharedStyles.eyebrow}>
                  ROOM {selectedRoom.room_number} • FLOOR {selectedRoom.floor} • {selectedRoom.room_type}
                </Text>
                <Text style={sharedStyles.muted}>
                  {checkInDate} → {checkOutDate} ({nightsCount} night{nightsCount > 1 ? "s" : ""}) • {guestCount} member{guestCount > 1 ? "s" : ""} (Max {selectedRoom.max_guests})
                </Text>
              </View>
            </View>

            <View style={sharedStyles.softPanel}>
              <Text style={sharedStyles.eyebrow}>PRICE BREAKDOWN</Text>
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.muted}>
                  Base Room Rate ({formatMoney(baseNightly)} × {nightsCount} night
                  {nightsCount > 1 ? "s" : ""})
                </Text>
                <Text style={{ fontWeight: "700", color: COLORS.navy }}>{formatMoney(baseTotalCents)}</Text>
              </View>
              {extraGuests > 0 && extraTotalCents > 0 && (
                <View style={sharedStyles.rowBetween}>
                  <Text style={sharedStyles.muted}>
                    Extra Members ({extraGuests} × {formatMoney(extraNightly)} × {nightsCount} night
                    {nightsCount > 1 ? "s" : ""})
                  </Text>
                  <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                    +{formatMoney(extraTotalCents)}
                  </Text>
                </View>
              )}
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.muted}>
                  Effective Rate ({guestCount} {guestCount === 1 ? "member" : "members"})
                </Text>
                <Text style={{ fontWeight: "600", color: COLORS.teal }}>
                  {formatMoney(selectedRoom.nightly_rate_cents)} / night
                </Text>
              </View>
              <View
                style={[
                  sharedStyles.rowBetween,
                  { borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: 8, marginTop: 4 },
                ]}
              >
                <Text style={sharedStyles.subheading}>Total Stay Folio</Text>
                <Text style={{ fontFamily: SERIF_FONT, fontSize: 21, fontWeight: "700", color: COLORS.navy }}>
                  {formatMoney(totalCents)}
                </Text>
              </View>
            </View>
          </View>

          {/* Identity Verification Before Room Confirmation */}
          <View style={sharedStyles.card}>
            <View style={sharedStyles.rowBetween}>
              <View>
                <Text style={sharedStyles.eyebrow}>VERIFICATION REQUIRED</Text>
                <Text style={sharedStyles.subheading}>Government ID Check (Fernet Encrypted)</Text>
              </View>
              <View
                style={[
                  sharedStyles.badge,
                  { backgroundColor: isIdVerified ? COLORS.greenSoft : COLORS.amberSoft },
                ]}
              >
                <Text
                  style={[
                    sharedStyles.badgeText,
                    { color: isIdVerified ? COLORS.green : COLORS.amber },
                  ]}
                >
                  {isIdVerified ? "ID_VERIFIED ✓" : "PENDING"}
                </Text>
              </View>
            </View>

            <View style={sharedStyles.rowWrap}>
              {DOC_TYPES.map((dt) => (
                <Pressable
                  key={dt}
                  onPress={() => setDocType(dt)}
                  style={[
                    sharedStyles.badge,
                    {
                      backgroundColor: docType === dt ? COLORS.navy : COLORS.surfaceSoft,
                      borderWidth: 1,
                      borderColor: docType === dt ? COLORS.navy : COLORS.border,
                    },
                  ]}
                >
                  <Text style={[sharedStyles.badgeText, { color: docType === dt ? "#FFF" : COLORS.navy }]}>
                    {dt.replace("_", " ")}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Pressable
              disabled={bookingBusy}
              onPress={() => void handlePreBookingIdUpload()}
              style={[sharedStyles.btnOutline, styles.pillRowBtn]}
            >
              <Ionicons name="shield-checkmark-outline" size={16} color={COLORS.navy} />
              <Text style={sharedStyles.btnTextDark}>
                {isIdVerified ? "ID Verified ✓ (Re-Upload if Needed)" : "Upload Government ID Photo / PDF"}
              </Text>
            </Pressable>
          </View>

          <View style={[sharedStyles.softPanel, { flexDirection: "row", gap: 10, alignItems: "center" }]}>
            <Ionicons name="sparkles-outline" size={18} color={COLORS.teal} />
            <Text style={[sharedStyles.muted, { flex: 1 }]}>
              Confirming dispatches immediate cleaning & inspection instructions for Room{" "}
              {selectedRoom.room_number} to Staff. Your private Digital Key unlocks as soon as staff mark it CLEAN.
            </Text>
          </View>

          <Pressable
            disabled={bookingBusy || !isIdVerified}
            onPress={() => void handleConfirmRoomBooking()}
            style={[
              sharedStyles.btnPrimary,
              styles.pillRowBtn,
              { opacity: !bookingBusy && isIdVerified ? 1 : 0.5 },
            ]}
          >
            {bookingBusy && <ActivityIndicator size="small" color="#FFFFFF" />}
            <Text style={sharedStyles.btnTextLight}>
              {bookingBusy
                ? `Reserving Room ${selectedRoom.room_number}...`
                : isIdVerified
                  ? `Confirm Booking (Room ${selectedRoom.room_number})`
                  : "Upload ID Above to Confirm Booking"}
            </Text>
            {!bookingBusy && <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />}
          </Pressable>
        </ScrollView>
      );
    }

    return (
      <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
        <View style={sharedStyles.rowBetween}>
          <View>
            <Text style={sharedStyles.serifDisplay}>Destinations</Text>
            <Text style={sharedStyles.eyebrow}>EXCEPTIONAL PLACES. CURATED HOME STAYS.</Text>
          </View>
          <Pressable onPress={() => setSearchOpen((v) => !v)} style={styles.iconCircle}>
            <Ionicons name="search-outline" size={18} color={COLORS.navy} />
          </Pressable>
        </View>

        {searchOpen && (
          <TextInput
            value={searchQuery}
            onChangeText={setSearchQuery}
            placeholder="Search villas, suites, rooms..."
            placeholderTextColor={COLORS.muted}
            style={[sharedStyles.input, { backgroundColor: COLORS.card }]}
          />
        )}

        <View style={sharedStyles.rowWrap}>
          {[
            { key: "ALL", label: "All" },
            { key: "VILLA", label: "Villas (401–405)" },
            { key: "SUITE", label: "Suites (301–305)" },
            { key: "DELUXE", label: "Deluxe (201–205)" },
            { key: "STANDARD", label: "Studios (101–105)" },
          ].map((chip) => {
            const active = selectedCategory === chip.key;
            return (
              <Pressable
                key={chip.key}
                onPress={() => setSelectedCategory(chip.key)}
                style={[
                  sharedStyles.badge,
                  {
                    paddingVertical: 7,
                    paddingHorizontal: 14,
                    backgroundColor: active ? COLORS.navy : COLORS.card,
                    borderWidth: 1,
                    borderColor: active ? COLORS.navy : COLORS.border,
                  },
                ]}
              >
                <Text
                  style={{
                    fontSize: 12,
                    fontWeight: "600",
                    color: active ? "#FFFFFF" : COLORS.navy,
                  }}
                >
                  {chip.label}
                </Text>
              </Pressable>
            );
          })}
        </View>

        {filteredCatalog.map((item) => (
          <Pressable
            key={item.id}
            onPress={() => {
              setSelectedStay(item);
              setSelectedRoom(null);
              setExploreStep("ROOM_PICKER");
            }}
            style={styles.destinationCard}
          >
            <View style={styles.destinationImgWrap}>
              <Image source={item.image} style={styles.destinationImg} resizeMode="cover" />
              <View style={styles.priceBadgePill}>
                <Text style={{ fontSize: 11, fontWeight: "700", color: COLORS.navy }}>
                  From ₹{item.pricePerNightInr.toLocaleString("en-IN")} / night
                </Text>
              </View>
            </View>
            <View style={styles.destinationCardBody}>
              <View style={{ flex: 1, gap: 3 }}>
                <Text style={sharedStyles.heading}>{item.title}</Text>
                <Text style={sharedStyles.eyebrow}>
                  {item.location} • {item.guestsLabel.toUpperCase()}
                </Text>
              </View>
              <Ionicons name="arrow-forward" size={18} color={COLORS.navy} />
            </View>
          </Pressable>
        ))}
      </ScrollView>
    );
  };

  const renderAboutTab = () => (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      <View style={[sharedStyles.card, { padding: 0, overflow: "hidden" }]}>
        <Image source={HERO_VILLA_IMAGE} style={{ width: "100%", height: 180 }} resizeMode="cover" />
        <View style={{ padding: 18, gap: 10 }}>
          <Text style={sharedStyles.eyebrow}>ABOUT AZURE & OAK HOME STAYS</Text>
          <Text style={sharedStyles.serifDisplay}>Coastal Calm, Modern Hospitality</Text>
          <Text style={sharedStyles.muted}>
            Perched along Kovalam Cliffside Bay in coastal Kerala, Azure & Oak Home Stays brings together 20 private residences across four curated tiers — pairing warm oak interiors and private terraces with instant mobile check-in, contactless smart-lock keys, coastal dining, and recreation club access.
          </Text>
        </View>
      </View>

      <View style={sharedStyles.card}>
        <Text style={sharedStyles.eyebrow}>ACCOMMODATIONS & CAPACITY</Text>
        <Text style={sharedStyles.subheading}>Residences Tailored to Your Group</Text>
        <View style={sharedStyles.softPanel}>
          {CURATED_STAYS.map((stayTier) => (
            <View key={stayTier.id} style={sharedStyles.rowBetween}>
              <View style={{ flex: 1 }}>
                <Text style={{ fontSize: 13, fontWeight: "700", color: COLORS.navy }}>
                  {stayTier.title} ({stayTier.roomType})
                </Text>
                <Text style={sharedStyles.muted}>{stayTier.bedLabel}</Text>
              </View>
              <View style={[sharedStyles.badge, { backgroundColor: COLORS.tealSoft }]}>
                <Text style={[sharedStyles.badgeText, { color: COLORS.teal }]}>
                  {stayTier.guestsLabel}
                </Text>
              </View>
            </View>
          ))}
        </View>
      </View>

      <View style={sharedStyles.card}>
        <Text style={sharedStyles.eyebrow}>CONTACT & CONCIERGE DESK</Text>
        <Text style={sharedStyles.subheading}>We Are Here 24/7</Text>
        <View style={sharedStyles.softPanel}>
          <View style={sharedStyles.rowBetween}>
            <Text style={sharedStyles.muted}>Address</Text>
            <Text style={{ fontWeight: "600", color: COLORS.navy, textAlign: "right", flex: 1 }}>
              42 Cliffside Promenade, Kovalam Bay, Kerala 695527
            </Text>
          </View>
          <View style={sharedStyles.rowBetween}>
            <Text style={sharedStyles.muted}>24/7 Front Desk</Text>
            <Text style={{ fontWeight: "700", color: COLORS.navy }}>+91 98470 55194</Text>
          </View>
          <View style={sharedStyles.rowBetween}>
            <Text style={sharedStyles.muted}>Reservations & WhatsApp</Text>
            <Text style={{ fontWeight: "700", color: COLORS.navy }}>+91 98470 55148</Text>
          </View>
          <View style={sharedStyles.rowBetween}>
            <Text style={sharedStyles.muted}>Email</Text>
            <Text style={{ fontWeight: "700", color: COLORS.teal }}>concierge@azureandoak-stays.in</Text>
          </View>
          <View style={sharedStyles.rowBetween}>
            <Text style={sharedStyles.muted}>Check-In / Checkout</Text>
            <Text style={{ fontWeight: "600", color: COLORS.navy }}>2:00 PM / 11:00 AM (Early checkout supported)</Text>
          </View>
        </View>
      </View>
    </ScrollView>
  );

  return (
    <SafeAreaView style={styles.root}>
      <StatusBar style="dark" />

      <View style={styles.header}>
        <View style={styles.headerRow}>
          <View>
            <Text style={styles.brandTitle}>Azure & Oak</Text>
            <Text style={styles.brandSub}>
              HOME STAYS • {session.displayName}
              {session.bookingRef ? ` • ${session.bookingRef}` : " • Select a Stay"}
            </Text>
          </View>
          <View style={styles.headerActions}>
            {session.bookingRef && (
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
            )}
            <Pressable
              onPress={() => {
                setSession(null);
                setStay(null);
                setSelectedRoom(null);
                setExploreStep("LIST");
                setActiveTab("explore");
              }}
              style={styles.signOutBtn}
            >
              <Text style={styles.signOutText}>Sign Out</Text>
            </Pressable>
          </View>
        </View>
      </View>

      {!session.isEmailVerified && (
        <View
          style={[
            styles.toast,
            {
              backgroundColor: COLORS.amberSoft,
              gap: 8,
              borderBottomWidth: 1,
              borderBottomColor: COLORS.border,
            },
          ]}
        >
          <Text style={{ color: COLORS.amber, fontWeight: "700", fontSize: 12 }}>
            Verify email ({session.email}) — Enter 6-digit OTP
            {session.verificationCode ? ` (Local OTP: ${session.verificationCode})` : ""}
          </Text>
          <View style={{ flexDirection: "row", gap: 8 }}>
            <TextInput
              value={otpInput}
              onChangeText={setOtpInput}
              placeholder="6-digit OTP"
              placeholderTextColor={COLORS.muted}
              style={[sharedStyles.input, { flex: 1, paddingVertical: 7, backgroundColor: COLORS.card }]}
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
        {activeTab === "explore" && renderExploreTab()}
        {activeTab === "about" && renderAboutTab()}

        {activeTab === "guest" &&
          (session.bookingRef ? (
            <GuestStayMfe {...mfeProps} />
          ) : (
            <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
              <View style={sharedStyles.card}>
                <Text style={sharedStyles.eyebrow}>NO ACTIVE STAY SELECTED</Text>
                <Text style={sharedStyles.heading}>Choose Your Room First</Text>
                <Text style={sharedStyles.muted}>
                  Explore our villas, suites, deluxe rooms, and studios, select an available room & dates, verify your ID, and get your private digital room key.
                </Text>
                <Pressable
                  onPress={() => {
                    setExploreStep("LIST");
                    setActiveTab("explore");
                  }}
                  style={[sharedStyles.btnPrimary, styles.pillRowBtn]}
                >
                  <Text style={sharedStyles.btnTextLight}>Explore Stays & Book Room</Text>
                  <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />
                </Pressable>
              </View>
            </ScrollView>
          ))}

        {activeTab === "service" && <ServiceConciergeMfe {...mfeProps} />}

        {activeTab === "amenities" &&
          (session.bookingRef ? (
            <AmenitiesDiningMfe {...mfeProps} />
          ) : (
            <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
              <View style={sharedStyles.card}>
                <Text style={sharedStyles.heading}>Reserve a Room for Dining & Amenities</Text>
                <Pressable
                  onPress={() => setActiveTab("explore")}
                  style={[sharedStyles.btnPrimary, styles.pillRowBtn]}
                >
                  <Text style={sharedStyles.btnTextLight}>Explore Available Rooms</Text>
                </Pressable>
              </View>
            </ScrollView>
          ))}

        {activeTab === "checkout" &&
          (session.bookingRef ? (
            <CheckoutMfe
              {...mfeProps}
              onBookAnotherStay={() => {
                setSession((prev) => (prev ? { ...prev, bookingRef: null } : prev));
                setStay(null);
                setSelectedRoom(null);
                setExploreStep("LIST");
                setActiveTab("explore");
              }}
            />
          ) : (
            <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
              <View style={sharedStyles.card}>
                <Text style={sharedStyles.eyebrow}>CHECKOUT</Text>
                <Text style={sharedStyles.heading}>No Active Stay to Checkout</Text>
                <Text style={sharedStyles.muted}>
                  Reserve a room first — once checked in, you can settle all folio charges and checkout anytime from this page.
                </Text>
                <Pressable
                  onPress={() => {
                    setExploreStep("LIST");
                    setActiveTab("explore");
                  }}
                  style={[sharedStyles.btnPrimary, styles.pillRowBtn]}
                >
                  <Text style={sharedStyles.btnTextLight}>Explore Available Rooms</Text>
                </Pressable>
              </View>
            </ScrollView>
          ))}
      </View>

      <View style={styles.tabBar}>
        {(
          [
            { key: "explore", label: "Explore", icon: "compass-outline" },
            { key: "guest", label: "Stay & Key", icon: "key-outline" },
            { key: "service", label: "Concierge", icon: "chatbubble-ellipses-outline" },
            { key: "amenities", label: "Dining & Play", icon: "restaurant-outline" },
            { key: "checkout", label: "Checkout", icon: "receipt-outline" },
            { key: "about", label: "About", icon: "information-circle-outline" },
          ] as const
        ).map((tab) => {
          const active = activeTab === tab.key;
          return (
            <Pressable
              key={tab.key}
              onPress={() => setActiveTab(tab.key)}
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

      <ChatbotPopup
        apiBaseUrl={apiBaseUrl}
        accessToken={session.accessToken}
        graphqlRequest={gql}
        stay={stay}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  welcomeBg: { flex: 1, width: "100%", height: "100%" },
  welcomeScrim: {
    flex: 1,
    backgroundColor: "rgba(9, 24, 41, 0.56)",
    justifyContent: "center",
  },
  authBackdropScrim: {
    flex: 1,
    backgroundColor: "rgba(10, 26, 44, 0.50)",
  },
  welcomeScroll: {
    flexGrow: 1,
    justifyContent: "space-between",
    padding: 20,
    paddingVertical: 28,
    maxWidth: 720,
    width: "100%",
    alignSelf: "center",
    gap: 20,
  },
  welcomeTopBar: {
    flexDirection: "row",
    justifyContent: "space-between",
    flexWrap: "wrap",
    gap: 10,
  },
  welcomeBrandPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    backgroundColor: "rgba(15, 43, 70, 0.72)",
    borderWidth: 1,
    borderColor: "rgba(255, 255, 255, 0.22)",
    paddingHorizontal: 13,
    paddingVertical: 7,
    borderRadius: 999,
  },
  welcomeBrandPillText: {
    color: "#FFFFFF",
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 1.1,
  },
  welcomeGlassCard: {
    backgroundColor: "rgba(12, 32, 54, 0.78)",
    borderRadius: 24,
    padding: 24,
    borderWidth: 1,
    borderColor: "rgba(255, 255, 255, 0.22)",
    gap: 14,
    shadowColor: "#000",
    shadowOpacity: 0.35,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 10 },
  },
  welcomeEyebrow: {
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 1.8,
    color: "#7CE0D8",
  },
  welcomeTitle: {
    fontFamily: SERIF_FONT,
    fontSize: 34,
    lineHeight: 40,
    fontWeight: "600",
    color: "#FFFFFF",
  },
  welcomeSubtitle: {
    fontSize: 14,
    lineHeight: 21,
    color: "#DFEAEF",
  },
  welcomeFeatPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    backgroundColor: "rgba(255, 255, 255, 0.12)",
    borderWidth: 1,
    borderColor: "rgba(255, 255, 255, 0.18)",
    paddingHorizontal: 11,
    paddingVertical: 6,
    borderRadius: 999,
  },
  welcomeDivider: {
    height: 1,
    backgroundColor: "rgba(255, 255, 255, 0.16)",
  },
  welcomeProgressTrack: {
    height: 5,
    borderRadius: 999,
    backgroundColor: "rgba(255, 255, 255, 0.18)",
    overflow: "hidden",
  },
  welcomeProgressFill: {
    height: "100%",
    backgroundColor: "#7CE0D8",
    borderRadius: 999,
  },
  welcomeOutlineBtn: {
    borderWidth: 1,
    borderColor: "rgba(255, 255, 255, 0.38)",
    backgroundColor: "rgba(255, 255, 255, 0.12)",
    paddingVertical: 13,
    paddingHorizontal: 20,
    borderRadius: 999,
    alignItems: "center",
    justifyContent: "center",
  },
  iconCircle: {
    width: 38,
    height: 38,
    borderRadius: 19,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: "center",
    justifyContent: "center",
  },
  unauthScrollContent: {
    padding: 18,
    paddingBottom: 32,
    gap: 16,
    maxWidth: 720,
    width: "100%",
    alignSelf: "center",
  },
  destinationCard: {
    backgroundColor: COLORS.card,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: COLORS.border,
    overflow: "hidden",
  },
  destinationImgWrap: {
    position: "relative",
    width: "100%",
    height: 185,
  },
  destinationImg: {
    width: "100%",
    height: "100%",
  },
  priceBadgePill: {
    position: "absolute",
    top: 12,
    right: 12,
    backgroundColor: "rgba(255,255,255,0.92)",
    paddingHorizontal: 12,
    paddingVertical: 5,
    borderRadius: 999,
  },
  destinationCardBody: {
    padding: 15,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 10,
  },
  detailTitle: {
    fontFamily: SERIF_FONT,
    fontSize: 28,
    fontWeight: "600",
    color: COLORS.navy,
  },
  highlightRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingTop: 10,
    borderTopWidth: 1,
    borderColor: COLORS.border,
  },
  highlightItem: {
    alignItems: "center",
    gap: 5,
    flex: 1,
  },
  highlightIconBox: {
    width: 38,
    height: 38,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceSoft,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: "center",
    justifyContent: "center",
  },
  roomOptionCard: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    padding: 14,
    borderRadius: 14,
    borderWidth: 1,
    gap: 10,
  },
  pillRowBtn: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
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
    letterSpacing: 0.6,
  },
  headerActions: { flexDirection: "row", alignItems: "center", gap: 8 },
  livePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
  },
  liveDot: { width: 7, height: 7, borderRadius: 4 },
  liveText: { fontSize: 11, fontWeight: "700" },
  signOutBtn: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.bg,
  },
  signOutText: { color: COLORS.navy, fontSize: 11, fontWeight: "700" },
  toast: { paddingHorizontal: 18, paddingVertical: 10 },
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

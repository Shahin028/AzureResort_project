import React, { useCallback, useEffect, useMemo, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { COLORS, SERIF_FONT, formatMoney, sharedStyles } from "../../shared/theme";
import { SectionHeroCard } from "../../shared/SectionHeroCard";
import { REPAIR_HERO_IMAGE, stayOptionForRoomType } from "../../shared/staysCatalog";
import { MfeProps } from "../../shared/types";

interface ServiceRequestItem {
  id: string;
  bookingId: string;
  roomNumber: string;
  category: string;
  description: string;
  status: string;
  assignedStaffName?: string | null;
  createdAt: string;
}

const CATEGORIES = [
  { key: "TOWELS", label: "Extra Towels" },
  { key: "PILLOWS", label: "Pillows" },
  { key: "AC_REPAIR", label: "AC Repair" },
  { key: "LATE_CHECKOUT", label: "Extend / Late Checkout" },
  { key: "MAINTENANCE", label: "Maintenance" },
];

type LateCheckoutSlot = "11:00" | "14:00" | "17:00";

const LATE_SLOTS: { key: LateCheckoutSlot; label: string; feeCents: number }[] = [
  { key: "11:00", label: "11:00 AM (Standard)", feeCents: 0 },
  { key: "14:00", label: "2:00 PM (+₹1,000)", feeCents: 100000 },
  { key: "17:00", label: "5:00 PM (+₹2,000)", feeCents: 200000 },
];

function shiftIsoDate(isoDate: string, days: number): string {
  const parts = isoDate.slice(0, 10).split("-").map((n) => parseInt(n, 10));
  if (parts.length !== 3 || parts.some(Number.isNaN)) return isoDate;
  const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + days));
  return d.toISOString().slice(0, 10);
}

function diffDaysIso(fromIso: string, toIso: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(fromIso) || !/^\d{4}-\d{2}-\d{2}$/.test(toIso)) {
    return null;
  }
  const a = Date.parse(`${fromIso}T00:00:00Z`);
  const b = Date.parse(`${toIso}T00:00:00Z`);
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.round((b - a) / 86400000);
}

export function ServiceConciergeMfe({
  apiBaseUrl,
  accessToken,
  graphqlRequest,
  stay,
  refreshStay,
  lastWsEvent,
  isStaffMode,
  onNotify,
}: MfeProps) {
  const [category, setCategory] = useState("TOWELS");
  const [description, setDescription] = useState("");
  const [requests, setRequests] = useState<ServiceRequestItem[]>([]);
  const [busy, setBusy] = useState(false);

  const currentCheckInDate = useMemo(
    () => (stay?.etaAt ? stay.etaAt.slice(0, 10) : new Date().toISOString().slice(0, 10)),
    [stay?.etaAt],
  );
  const currentCheckOutDate = useMemo(
    () => (stay?.checkOutAt ? stay.checkOutAt.slice(0, 10) : shiftIsoDate(currentCheckInDate, 2)),
    [stay?.checkOutAt, currentCheckInDate],
  );

  const [targetCheckOutDate, setTargetCheckOutDate] = useState(currentCheckOutDate);
  const [lateSlot, setLateSlot] = useState<LateCheckoutSlot>("11:00");
  const [modifyBusy, setModifyBusy] = useState(false);

  useEffect(() => {
    setTargetCheckOutDate(currentCheckOutDate);
  }, [currentCheckOutDate]);

  const loadData = useCallback(async () => {
    if (!stay) return;
    try {
      const data = await graphqlRequest<{
        serviceRequests: ServiceRequestItem[];
      }>(
        `query($bookingId: UUID!) {
          serviceRequests(bookingId: $bookingId) {
            id bookingId roomNumber category description status assignedStaffName createdAt
          }
        }`,
        { bookingId: stay.bookingId },
      );
      setRequests(data.serviceRequests);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed loading service requests", "error");
    }
  }, [graphqlRequest, onNotify, stay]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (!lastWsEvent) return;
    if (["service_requested", "service_status", "stay_modified"].includes(lastWsEvent.type)) {
      void loadData();
      if (lastWsEvent.type === "stay_modified") {
        void refreshStay();
      }
    }
  }, [lastWsEvent, loadData, refreshStay]);

  // Infer current nightly rate from ROOM folio lines or tier default for accurate live bill preview
  const estimatedPerNightCents = useMemo(() => {
    if (!stay) return 450000;
    const origNights = Math.max(1, diffDaysIso(currentCheckInDate, currentCheckOutDate) || 1);
    const roomSum = stay.folioItems
      .filter((f) => f.category === "ROOM")
      .reduce((acc, f) => acc + f.amountCents, 0);
    if (roomSum > 0) return Math.round(roomSum / origNights);
    const tier = stayOptionForRoomType(stay.room.roomType);
    return tier.pricePerNightInr * 100;
  }, [stay, currentCheckInDate, currentCheckOutDate]);

  const stayPreview = useMemo(() => {
    const cleanTarget = targetCheckOutDate.trim();
    const minCheckout = shiftIsoDate(currentCheckInDate, 1);
    const deltaNights = diffDaysIso(currentCheckOutDate, cleanTarget);
    const validDate =
      deltaNights !== null && (diffDaysIso(currentCheckInDate, cleanTarget) ?? 0) >= 1;
    const deltaRoomCents = validDate && deltaNights !== null ? deltaNights * estimatedPerNightCents : 0;
    const slotObj = LATE_SLOTS.find((s) => s.key === lateSlot) || LATE_SLOTS[0];
    const totalDeltaCents = deltaRoomCents + slotObj.feeCents;
    return {
      minCheckout,
      deltaNights: deltaNights ?? 0,
      validDate,
      deltaRoomCents,
      lateFeeCents: slotObj.feeCents,
      totalDeltaCents,
      hasChange: (deltaNights ?? 0) !== 0 || slotObj.feeCents > 0,
    };
  }, [targetCheckOutDate, currentCheckInDate, currentCheckOutDate, estimatedPerNightCents, lateSlot]);

  const submitRequest = async () => {
    if (!stay) return;
    const text = description.trim() || `Requesting ${category.toLowerCase().replace("_", " ")}`;
    setBusy(true);
    try {
      await graphqlRequest(
        `mutation($input: ServiceRequestInput!) {
          createServiceRequest(input: $input) { id status }
        }`,
        {
          input: {
            bookingId: stay.bookingId,
            guestId: stay.guest.id,
            roomNumber: stay.room.roomNumber,
            category,
            description: text,
          },
        },
      );
      setDescription("");
      await loadData();
      onNotify("Service request sent! Tracking status live.", "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Request failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const submitStayModification = async () => {
    if (!stay || !stayPreview.validDate || !stayPreview.hasChange) return;
    setModifyBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/bookings/${stay.bookingId}/modify-stay`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        },
        body: JSON.stringify({
          new_check_out_date: targetCheckOutDate.trim(),
          late_checkout_until: lateSlot,
          notes: description.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data?.detail || "Could not update stay checkout");
      }
      setDescription("");
      await Promise.all([refreshStay(), loadData()]);
      onNotify(
        `Stay updated to ${data.new_check_out_date} (${data.total_change_cents >= 0 ? "+" : "−"}${formatMoney(Math.abs(data.total_change_cents))} on folio).`,
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Stay modification failed", "error");
    } finally {
      setModifyBusy(false);
    }
  };

  const updateStatus = async (requestId: string, status: string) => {
    try {
      await graphqlRequest(
        `mutation($requestId: String!, $status: String!) {
          updateServiceRequestStatus(requestId: $requestId, status: $status) { id status }
        }`,
        { requestId, status },
      );
      await loadData();
      onNotify(`Request updated to ${status}`, "info");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Status update failed", "error");
    }
  };

  const statusColors = (st: string) => {
    if (st === "DONE") return { bg: COLORS.greenSoft, fg: COLORS.green };
    if (st === "IN_PROGRESS" || st === "ASSIGNED") return { bg: COLORS.tealSoft, fg: COLORS.teal };
    return { bg: COLORS.amberSoft, fg: COLORS.amber };
  };

  if (!stay) {
    return (
      <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
        <SectionHeroCard
          image={REPAIR_HERO_IMAGE}
          eyebrow="24-HOUR HOME STAY CONCIERGE"
          title="Room Care & Stay Extensions"
          subtitle="Request towels, repairs, or extend your checkout date once a stay is active."
        />
        <View style={sharedStyles.card}>
          <Text style={sharedStyles.subheading}>Reserve a Room First</Text>
          <Text style={sharedStyles.muted}>
            Book a room from the Explore tab to unlock room service dispatch and stay date modifications. You can also tap the AI Chatbot button on the right to ask about rooms, menu, games, or +91 contacts anytime!
          </Text>
        </View>
      </ScrollView>
    );
  }

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      <SectionHeroCard
        image={REPAIR_HERO_IMAGE}
        eyebrow="24-HOUR HOME STAY CONCIERGE"
        title="Room Care, Towels & Checkout Extensions"
        subtitle="Request linens, maintenance, or add extra days / late checkout with automatic bill updates."
      />

      {/* Create Service Request OR Modify Checkout Dates & Bill */}
      <View style={sharedStyles.card}>
        <Text style={sharedStyles.subheading}>Select Request Type</Text>
        <View style={sharedStyles.rowWrap}>
          {CATEGORIES.map((c) => (
            <Pressable
              key={c.key}
              onPress={() => setCategory(c.key)}
              style={[
                sharedStyles.badge,
                {
                  paddingVertical: 7,
                  paddingHorizontal: 12,
                  backgroundColor: category === c.key ? COLORS.navy : COLORS.bg,
                  borderWidth: 1,
                  borderColor: COLORS.border,
                },
              ]}
            >
              <Text
                style={[
                  sharedStyles.badgeText,
                  { color: category === c.key ? "#FFF" : COLORS.text },
                ]}
              >
                {c.label}
              </Text>
            </Pressable>
          ))}
        </View>

        {category === "LATE_CHECKOUT" ? (
          <View style={{ gap: 12 }}>
            <View style={sharedStyles.softPanel}>
              <Text style={sharedStyles.eyebrow}>MODIFY CHECK-OUT DATE & FOLIO</Text>
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.muted}>Current Stay</Text>
                <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                  {currentCheckInDate} to {currentCheckOutDate}
                </Text>
              </View>
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.muted}>Room Rate</Text>
                <Text style={{ fontWeight: "600", color: COLORS.teal }}>
                  {formatMoney(estimatedPerNightCents)} / night
                </Text>
              </View>
            </View>

            <Text style={sharedStyles.eyebrow}>QUICK EXTEND OR SHIFT CHECK-OUT DATE</Text>
            <View style={sharedStyles.rowWrap}>
              <Pressable
                onPress={() => setTargetCheckOutDate(shiftIsoDate(currentCheckOutDate, 1))}
                style={[
                  sharedStyles.badge,
                  {
                    paddingVertical: 7,
                    paddingHorizontal: 12,
                    backgroundColor:
                      targetCheckOutDate === shiftIsoDate(currentCheckOutDate, 1)
                        ? COLORS.teal
                        : COLORS.surfaceSoft,
                  },
                ]}
              >
                <Text
                  style={{
                    fontSize: 12,
                    fontWeight: "700",
                    color:
                      targetCheckOutDate === shiftIsoDate(currentCheckOutDate, 1)
                        ? "#FFFFFF"
                        : COLORS.navy,
                  }}
                >
                  +1 Next Day ({shiftIsoDate(currentCheckOutDate, 1)})
                </Text>
              </Pressable>
              <Pressable
                onPress={() => setTargetCheckOutDate(shiftIsoDate(currentCheckOutDate, 2))}
                style={[
                  sharedStyles.badge,
                  {
                    paddingVertical: 7,
                    paddingHorizontal: 12,
                    backgroundColor:
                      targetCheckOutDate === shiftIsoDate(currentCheckOutDate, 2)
                        ? COLORS.teal
                        : COLORS.surfaceSoft,
                  },
                ]}
              >
                <Text
                  style={{
                    fontSize: 12,
                    fontWeight: "700",
                    color:
                      targetCheckOutDate === shiftIsoDate(currentCheckOutDate, 2)
                        ? "#FFFFFF"
                        : COLORS.navy,
                  }}
                >
                  +2 Days ({shiftIsoDate(currentCheckOutDate, 2)})
                </Text>
              </Pressable>
            </View>

            <View style={sharedStyles.rowBetween}>
              <Pressable
                onPress={() => {
                  const candidate = shiftIsoDate(targetCheckOutDate, -1);
                  if ((diffDaysIso(currentCheckInDate, candidate) ?? 0) >= 1) {
                    setTargetCheckOutDate(candidate);
                  }
                }}
                style={sharedStyles.btnOutline}
              >
                <Text style={sharedStyles.btnTextDark}>−1 Day</Text>
              </Pressable>
              <TextInput
                value={targetCheckOutDate}
                onChangeText={setTargetCheckOutDate}
                placeholder="YYYY-MM-DD"
                placeholderTextColor={COLORS.muted}
                style={[sharedStyles.input, { flex: 1, textAlign: "center", fontWeight: "700" }]}
              />
              <Pressable
                onPress={() => setTargetCheckOutDate(shiftIsoDate(targetCheckOutDate, 1))}
                style={sharedStyles.btnOutline}
              >
                <Text style={sharedStyles.btnTextDark}>+1 Day</Text>
              </Pressable>
            </View>

            <Text style={sharedStyles.eyebrow}>CHECKOUT TIME ON {targetCheckOutDate}</Text>
            <View style={sharedStyles.rowWrap}>
              {LATE_SLOTS.map((slot) => (
                <Pressable
                  key={slot.key}
                  onPress={() => setLateSlot(slot.key)}
                  style={[
                    sharedStyles.badge,
                    {
                      paddingVertical: 7,
                      paddingHorizontal: 11,
                      backgroundColor: lateSlot === slot.key ? COLORS.navy : COLORS.bg,
                      borderWidth: 1,
                      borderColor: lateSlot === slot.key ? COLORS.navy : COLORS.border,
                    },
                  ]}
                >
                  <Text
                    style={{
                      fontSize: 11,
                      fontWeight: "700",
                      color: lateSlot === slot.key ? "#FFFFFF" : COLORS.navy,
                    }}
                  >
                    {slot.label}
                  </Text>
                </Pressable>
              ))}
            </View>

            <View style={sharedStyles.softPanel}>
              <Text style={sharedStyles.eyebrow}>BILL & FOLIO PREVIEW</Text>
              {!stayPreview.validDate ? (
                <Text style={{ fontSize: 12, color: COLORS.red, fontWeight: "600" }}>
                  Enter a valid YYYY-MM-DD check-out date on or after {stayPreview.minCheckout}.
                </Text>
              ) : (
                <>
                  <View style={sharedStyles.rowBetween}>
                    <Text style={sharedStyles.muted}>
                      Date Change ({stayPreview.deltaNights >= 0 ? `+${stayPreview.deltaNights}` : stayPreview.deltaNights} night{Math.abs(stayPreview.deltaNights) === 1 ? "" : "s"})
                    </Text>
                    <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                      {stayPreview.deltaRoomCents >= 0 ? "+" : "−"}
                      {formatMoney(Math.abs(stayPreview.deltaRoomCents))}
                    </Text>
                  </View>
                  {stayPreview.lateFeeCents > 0 && (
                    <View style={sharedStyles.rowBetween}>
                      <Text style={sharedStyles.muted}>Late Checkout Fee ({lateSlot})</Text>
                      <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                        +{formatMoney(stayPreview.lateFeeCents)}
                      </Text>
                    </View>
                  )}
                  <View
                    style={[
                      sharedStyles.rowBetween,
                      { borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: 8, marginTop: 2 },
                    ]}
                  >
                    <Text style={sharedStyles.subheading}>Updated Folio Total</Text>
                    <Text style={{ fontFamily: SERIF_FONT, fontSize: 19, fontWeight: "700", color: COLORS.navy }}>
                      {formatMoney(Math.max(0, stay.folioTotalCents + stayPreview.totalDeltaCents))}
                    </Text>
                  </View>
                </>
              )}
            </View>

            <TextInput
              value={description}
              onChangeText={setDescription}
              placeholder="Optional note (e.g. flight rescheduled to next evening)..."
              placeholderTextColor={COLORS.muted}
              style={sharedStyles.input}
            />

            <Pressable
              disabled={modifyBusy || !stayPreview.validDate || !stayPreview.hasChange}
              onPress={() => void submitStayModification()}
              style={[
                sharedStyles.btnTeal,
                {
                  flexDirection: "row",
                  gap: 8,
                  opacity: !modifyBusy && stayPreview.validDate && stayPreview.hasChange ? 1 : 0.5,
                },
              ]}
            >
              {modifyBusy && <ActivityIndicator size="small" color="#FFFFFF" />}
              <Text style={sharedStyles.btnTextLight}>
                {modifyBusy
                  ? "Updating Stay & Folio..."
                  : stayPreview.hasChange
                    ? `Confirm Update (${stayPreview.totalDeltaCents >= 0 ? "+" : "−"}${formatMoney(Math.abs(stayPreview.totalDeltaCents))})`
                    : "Choose +1 Day, New Date, or Late Slot"}
              </Text>
            </Pressable>
          </View>
        ) : (
          <>
            <TextInput
              value={description}
              onChangeText={setDescription}
              placeholder="Optional details (e.g. Room AC making noise, need 2 bath towels)..."
              placeholderTextColor={COLORS.muted}
              style={sharedStyles.input}
            />
            <Pressable disabled={busy} onPress={() => void submitRequest()} style={sharedStyles.btnPrimary}>
              <Text style={sharedStyles.btnTextLight}>Submit Request</Text>
            </Pressable>
          </>
        )}
      </View>

      {/* Live Service Requests */}
      <View style={sharedStyles.card}>
        <View style={sharedStyles.rowBetween}>
          <Text style={sharedStyles.subheading}>Live Request Tracker ({requests.length})</Text>
          <Pressable onPress={() => void loadData()}>
            <Text style={{ color: COLORS.teal, fontWeight: "700" }}>Refresh</Text>
          </Pressable>
        </View>
        {requests.length === 0 ? (
          <Text style={sharedStyles.muted}>No active requests for this room.</Text>
        ) : (
          requests.map((req) => {
            const c = statusColors(req.status);
            return (
              <View
                key={req.id}
                style={{
                  padding: 12,
                  borderRadius: 10,
                  backgroundColor: COLORS.bg,
                  gap: 6,
                }}
              >
                <View style={sharedStyles.rowBetween}>
                  <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                    {req.category} • Room {req.roomNumber}
                  </Text>
                  <View style={[sharedStyles.badge, { backgroundColor: c.bg }]}>
                    <Text style={[sharedStyles.badgeText, { color: c.fg }]}>{req.status}</Text>
                  </View>
                </View>
                <Text style={{ color: COLORS.text, fontSize: 13 }}>{req.description}</Text>
                {req.assignedStaffName && (
                  <Text style={sharedStyles.muted}>Assigned: {req.assignedStaffName}</Text>
                )}
                {isStaffMode && req.status !== "DONE" && (
                  <View style={sharedStyles.rowWrap}>
                    <Pressable
                      onPress={() => void updateStatus(req.id, "IN_PROGRESS")}
                      style={sharedStyles.btnOutline}
                    >
                      <Text style={sharedStyles.btnTextDark}>In Progress</Text>
                    </Pressable>
                    <Pressable
                      onPress={() => void updateStatus(req.id, "DONE")}
                      style={sharedStyles.btnTeal}
                    >
                      <Text style={sharedStyles.btnTextLight}>Mark Done ✓</Text>
                    </Pressable>
                  </View>
                )}
              </View>
            );
          })
        )}
      </View>
    </ScrollView>
  );
}

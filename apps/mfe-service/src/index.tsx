import React, { useCallback, useEffect, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { COLORS, sharedStyles } from "../../shared/theme";
import { SectionHeroCard } from "../../shared/SectionHeroCard";
import { REPAIR_HERO_IMAGE } from "../../shared/staysCatalog";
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

interface ChatMsg {
  id: string;
  sender: string;
  message: string;
  createdAt: string;
}

const CATEGORIES = [
  { key: "TOWELS", label: "Extra Towels" },
  { key: "PILLOWS", label: "Pillows" },
  { key: "AC_REPAIR", label: "AC Repair" },
  { key: "LATE_CHECKOUT", label: "Late Checkout" },
  { key: "MAINTENANCE", label: "Maintenance" },
];

export function ServiceConciergeMfe({
  apiBaseUrl,
  accessToken,
  graphqlRequest,
  stay,
  lastWsEvent,
  isStaffMode,
  onNotify,
}: MfeProps) {
  const [category, setCategory] = useState("TOWELS");
  const [description, setDescription] = useState("");
  const [requests, setRequests] = useState<ServiceRequestItem[]>([]);
  const [chatMsgs, setChatMsgs] = useState<ChatMsg[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [busy, setBusy] = useState(false);

  const QUICK_PROMPTS = [
    "Rooms & INR rates",
    "What food is on the menu?",
    "Pool, games & spa info",
    "Hotel address & +91 contact",
    "Check-in, key & my bill",
  ];

  const loadData = useCallback(async () => {
    if (!stay) return;
    try {
      const data = await graphqlRequest<{
        serviceRequests: ServiceRequestItem[];
        chatHistory: ChatMsg[];
      }>(
        `query($bookingId: UUID!) {
          serviceRequests(bookingId: $bookingId) {
            id bookingId roomNumber category description status assignedStaffName createdAt
          }
          chatHistory(bookingId: $bookingId) {
            id sender message createdAt
          }
        }`,
        { bookingId: stay.bookingId },
      );
      setRequests(data.serviceRequests);
      setChatMsgs(data.chatHistory);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed loading service requests", "error");
    }
  }, [graphqlRequest, onNotify, stay]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (!lastWsEvent) return;
    if (["service_requested", "service_status"].includes(lastWsEvent.type)) {
      void loadData();
    }
  }, [lastWsEvent, loadData]);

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

  const sendChat = async (overrideMsg?: string) => {
    const msg = (overrideMsg ?? chatInput).trim();
    if (!msg || chatBusy) return;
    if (!overrideMsg) setChatInput("");
    const historySnapshot = chatMsgs.slice(-8).map((m) => ({
      sender: m.sender,
      message: m.message,
    }));
    setChatMsgs((prev) => [
      ...prev,
      { id: `local-${Date.now()}`, sender: "GUEST", message: msg, createdAt: new Date().toISOString() },
    ]);
    setChatBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/concierge/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        },
        body: JSON.stringify({
          booking_id: stay?.bookingId || "",
          guest_id: stay?.guest?.id || "",
          room_number: stay?.room?.roomNumber || "",
          message: msg,
          history: historySnapshot,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setChatMsgs((prev) => [
          ...prev,
          {
            id: `agent-${Date.now()}`,
            sender: "CONCIERGE_AGENT",
            message: data.reply || "Handled by Azure & Oak AI Concierge.",
            createdAt: new Date().toISOString(),
          },
        ]);
      } else {
        setChatMsgs((prev) => [
          ...prev,
          {
            id: `info-${Date.now()}`,
            sender: "CONCIERGE_AGENT",
            message: "Azure & Oak AI Concierge is temporarily busy. Please try again shortly.",
            createdAt: new Date().toISOString(),
          },
        ]);
      }
    } catch {
      setChatMsgs((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          sender: "CONCIERGE_AGENT",
          message: "Could not reach the concierge chatbot right now; please try again.",
          createdAt: new Date().toISOString(),
        },
      ]);
    } finally {
      setChatBusy(false);
    }
  };

  const statusColors = (st: string) => {
    if (st === "DONE") return { bg: COLORS.greenSoft, fg: COLORS.green };
    if (st === "IN_PROGRESS" || st === "ASSIGNED") return { bg: COLORS.tealSoft, fg: COLORS.teal };
    return { bg: COLORS.amberSoft, fg: COLORS.amber };
  };

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      <SectionHeroCard
        image={REPAIR_HERO_IMAGE}
        eyebrow="24-HOUR HOME STAY CONCIERGE"
        title="Azure & Oak AI & Room Care"
        subtitle="Ask anything about rooms, INR tariffs, dining, pool & games, contact info, or request room care."
      />

      {/* Gemini AI Resort Chatbot (available before and during stay) */}
      <View style={sharedStyles.card}>
        <View style={sharedStyles.rowBetween}>
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={sharedStyles.eyebrow}>RESORT AI HELP DESK</Text>
            <Text style={sharedStyles.subheading}>Azure & Oak Chatbot</Text>
          </View>
          <View style={[sharedStyles.badge, { backgroundColor: COLORS.tealSoft }]}>
            <Text style={[sharedStyles.badgeText, { color: COLORS.teal }]}>Gemini AI</Text>
          </View>
        </View>
        <Text style={sharedStyles.muted}>
          Ask about available rooms, INR tariffs, dining menu, games & spa slots, +91 contact info, digital key, or your bill.
        </Text>
        <View style={sharedStyles.rowWrap}>
          {QUICK_PROMPTS.map((qp) => (
            <Pressable
              key={qp}
              disabled={chatBusy}
              onPress={() => void sendChat(qp)}
              style={[
                sharedStyles.badge,
                {
                  backgroundColor: COLORS.surfaceSoft,
                  borderWidth: 1,
                  borderColor: COLORS.border,
                  paddingVertical: 6,
                  paddingHorizontal: 11,
                },
              ]}
            >
              <Text style={{ fontSize: 11, fontWeight: "600", color: COLORS.navy }}>{qp}</Text>
            </Pressable>
          ))}
        </View>

        <View style={[sharedStyles.softPanel, { gap: 8 }]}>
          {chatMsgs.length === 0 && (
            <View
              style={{
                alignSelf: "flex-start",
                backgroundColor: COLORS.tealSoft,
                padding: 11,
                borderRadius: 12,
                maxWidth: "90%",
              }}
            >
              <Text style={{ color: COLORS.navy, fontSize: 13, lineHeight: 19 }}>
                Namaste! I&apos;m the Azure & Oak AI Concierge. Ask me anything about our 20 residences (₹4,500–₹14,000/night), live room availability, coastal dining, pool & game slots, Kovalam +91 contact info, or your stay!
              </Text>
            </View>
          )}
          {chatMsgs.map((m) => (
            <View
              key={m.id}
              style={{
                alignSelf: m.sender === "GUEST" ? "flex-end" : "flex-start",
                backgroundColor: m.sender === "GUEST" ? COLORS.navy : COLORS.tealSoft,
                padding: 11,
                borderRadius: 12,
                maxWidth: "88%",
              }}
            >
              <Text
                style={{
                  fontSize: 10,
                  fontWeight: "700",
                  color: m.sender === "GUEST" ? "#B8CBE0" : COLORS.teal,
                  marginBottom: 3,
                }}
              >
                {m.sender === "GUEST" ? "YOU" : "AZURE & OAK AI"}
              </Text>
              <Text
                style={{
                  color: m.sender === "GUEST" ? "#FFF" : COLORS.navy,
                  fontSize: 13,
                  lineHeight: 19,
                }}
              >
                {m.message}
              </Text>
            </View>
          ))}
          {chatBusy && (
            <View
              style={{
                alignSelf: "flex-start",
                backgroundColor: COLORS.tealSoft,
                paddingHorizontal: 12,
                paddingVertical: 8,
                borderRadius: 12,
              }}
            >
              <Text style={{ color: COLORS.teal, fontSize: 12, fontWeight: "600" }}>
                Thinking...
              </Text>
            </View>
          )}
        </View>

        <View style={sharedStyles.rowBetween}>
          <TextInput
            value={chatInput}
            onChangeText={setChatInput}
            onSubmitEditing={() => void sendChat()}
            returnKeyType="send"
            placeholder="Ask about rooms, food, timings, contact, bill..."
            placeholderTextColor={COLORS.muted}
            style={[sharedStyles.input, { flex: 1 }]}
          />
          <Pressable
            disabled={chatBusy || !chatInput.trim()}
            onPress={() => void sendChat()}
            style={[sharedStyles.btnTeal, { opacity: chatBusy || !chatInput.trim() ? 0.55 : 1 }]}
          >
            <Text style={sharedStyles.btnTextLight}>{chatBusy ? "..." : "Send"}</Text>
          </Pressable>
        </View>
      </View>

      {stay ? (
        <>
          {/* Create Request */}
          <View style={sharedStyles.card}>
            <Text style={sharedStyles.subheading}>Request Room Service or Maintenance</Text>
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
            <TextInput
              value={description}
              onChangeText={setDescription}
              placeholder="Optional details (e.g. Room AC making noise, need 2 bath towels)..."
              style={sharedStyles.input}
            />
            <Pressable disabled={busy} onPress={() => void submitRequest()} style={sharedStyles.btnPrimary}>
              <Text style={sharedStyles.btnTextLight}>Submit Request</Text>
            </Pressable>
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
        </>
      ) : (
        <View style={sharedStyles.card}>
          <Text style={sharedStyles.eyebrow}>ROOM CARE & MAINTENANCE</Text>
          <Text style={sharedStyles.muted}>
            Once you reserve a room in Explore, you can also dispatch towels, pillows, AC repair, and late checkout requests directly from here.
          </Text>
        </View>
      )}
    </ScrollView>
  );
}

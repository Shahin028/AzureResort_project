import React, { useCallback, useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { COLORS, SERIF_FONT, sharedStyles } from "../../shared/theme";
import { GraphqlRequestFn, StayData } from "../../shared/types";

interface ChatMsg {
  id: string;
  sender: string;
  message: string;
  createdAt: string;
}

interface ChatbotPopupProps {
  apiBaseUrl: string;
  accessToken: string;
  graphqlRequest: GraphqlRequestFn;
  stay: StayData | null;
}

const QUICK_PROMPTS = [
  "Rooms & INR rates",
  "Vegan menu options",
  "Pool, games & spa info",
  "Hotel address & +91 contact",
  "Check-in, key & my bill",
];

/** Floating right-side popup AI chatbot powered by Gemini Flash Lite across all Guest App tabs. */
export function ChatbotPopup({
  apiBaseUrl,
  accessToken,
  graphqlRequest,
  stay,
}: ChatbotPopupProps) {
  const [open, setOpen] = useState(false);
  const [chatMsgs, setChatMsgs] = useState<ChatMsg[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);

  const loadHistory = useCallback(async () => {
    if (!stay?.bookingId || !accessToken) return;
    try {
      const data = await graphqlRequest<{ chatHistory: ChatMsg[] }>(
        `query($bookingId: UUID!) {
          chatHistory(bookingId: $bookingId) { id sender message createdAt }
        }`,
        { bookingId: stay.bookingId },
      );
      setChatMsgs(data.chatHistory || []);
    } catch {
      // Ignore transient history load failure inside floating widget
    }
  }, [accessToken, graphqlRequest, stay?.bookingId]);

  useEffect(() => {
    if (open && stay?.bookingId) {
      void loadHistory();
    }
  }, [open, stay?.bookingId, loadHistory]);

  const sendChat = async (overrideMsg?: string) => {
    const msg = (overrideMsg ?? chatInput).trim();
    if (!msg || chatBusy) return;
    if (!overrideMsg) setChatInput("");
    const historySnapshot = chatMsgs.slice(-6).map((m) => ({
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
            message: data.reply || "Handled by Azure & Oak AI.",
            createdAt: new Date().toISOString(),
          },
        ]);
      } else {
        setChatMsgs((prev) => [
          ...prev,
          {
            id: `info-${Date.now()}`,
            sender: "CONCIERGE_AGENT",
            message: "AI Assistant is temporarily busy. Please try again shortly.",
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
          message: "Could not reach the chatbot right now; please try again.",
          createdAt: new Date().toISOString(),
        },
      ]);
    } finally {
      setChatBusy(false);
    }
  };

  return (
    <>
      {open && (
        <View style={styles.popupPanel}>
          <View style={styles.popupHeader}>
            <View style={{ flex: 1 }}>
              <Text style={{ fontSize: 10, fontWeight: "700", letterSpacing: 1.2, color: "#9CD6D2" }}>
                AZURE & OAK AI
              </Text>
              <Text style={{ fontFamily: SERIF_FONT, fontSize: 17, fontWeight: "600", color: "#FFFFFF" }}>
                Resort Chatbot
              </Text>
            </View>
            <View style={[sharedStyles.badge, { backgroundColor: "rgba(255,255,255,0.16)" }]}>
              <Text style={{ fontSize: 10, fontWeight: "700", color: "#FFFFFF" }}>Gemini</Text>
            </View>
            <Pressable
              onPress={() => setOpen(false)}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel="Close chatbot"
              style={styles.closeBtn}
            >
              <Ionicons name="close" size={18} color="#FFFFFF" />
            </Pressable>
          </View>

          <View style={styles.promptStrip}>
            <View style={sharedStyles.rowWrap}>
              {QUICK_PROMPTS.map((qp) => (
                <Pressable
                  key={qp}
                  disabled={chatBusy}
                  onPress={() => void sendChat(qp)}
                  style={styles.quickChip}
                >
                  <Text style={{ fontSize: 11, fontWeight: "600", color: COLORS.navy }}>{qp}</Text>
                </Pressable>
              ))}
            </View>
          </View>

          <ScrollView
            style={styles.messagesScroll}
            contentContainerStyle={{ padding: 12, gap: 8 }}
          >
            {chatMsgs.length === 0 && (
              <View style={[styles.bubbleBot, { maxWidth: "94%" }]}>
                <Text style={{ fontSize: 10, fontWeight: "700", color: COLORS.teal, marginBottom: 3 }}>
                  AZURE & OAK AI
                </Text>
                <Text style={{ color: COLORS.navy, fontSize: 13, lineHeight: 19 }}>
                  Namaste! Ask me anything about rooms & INR rates (₹4,500–₹14,000), menu items, games & spa slots, Kovalam +91 contact details, or your stay & bill.
                </Text>
              </View>
            )}
            {chatMsgs.map((m) => {
              const isGuest = m.sender === "GUEST";
              return (
                <View key={m.id} style={isGuest ? styles.bubbleGuest : styles.bubbleBot}>
                  <Text
                    style={{
                      fontSize: 10,
                      fontWeight: "700",
                      color: isGuest ? "#B8CBE0" : COLORS.teal,
                      marginBottom: 2,
                    }}
                  >
                    {isGuest ? "YOU" : "AZURE & OAK AI"}
                  </Text>
                  <Text style={{ color: isGuest ? "#FFFFFF" : COLORS.navy, fontSize: 13, lineHeight: 18 }}>
                    {m.message}
                  </Text>
                </View>
              );
            })}
            {chatBusy && (
              <View style={styles.bubbleBot}>
                <Text style={{ color: COLORS.teal, fontSize: 12, fontWeight: "600" }}>
                  Thinking...
                </Text>
              </View>
            )}
          </ScrollView>

          <View style={styles.inputRow}>
            <TextInput
              value={chatInput}
              onChangeText={setChatInput}
              onSubmitEditing={() => void sendChat()}
              returnKeyType="send"
              placeholder="Ask about rooms, food, contact, bill..."
              placeholderTextColor={COLORS.muted}
              style={[sharedStyles.input, { flex: 1, paddingVertical: 8 }]}
            />
            <Pressable
              disabled={chatBusy || !chatInput.trim()}
              onPress={() => void sendChat()}
              style={[
                sharedStyles.btnTeal,
                { paddingHorizontal: 14, paddingVertical: 10, opacity: chatBusy || !chatInput.trim() ? 0.55 : 1 },
              ]}
            >
              <Ionicons name="send" size={16} color="#FFFFFF" />
            </Pressable>
          </View>
        </View>
      )}

      <Pressable
        onPress={() => setOpen((v) => !v)}
        style={[styles.fab, open && { backgroundColor: COLORS.navy }]}
        accessibilityLabel="Toggle Azure & Oak Chatbot"
      >
        <Ionicons name={open ? "chevron-down" : "chatbubble-ellipses"} size={19} color="#FFFFFF" />
        <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 12 }}>
          {open ? "Hide Chat" : "AI Chatbot"}
        </Text>
      </Pressable>
    </>
  );
}

const styles = StyleSheet.create({
  fab: {
    position: "absolute",
    right: 16,
    bottom: 72,
    zIndex: 70,
    flexDirection: "row",
    alignItems: "center",
    gap: 7,
    backgroundColor: COLORS.teal,
    paddingHorizontal: 15,
    paddingVertical: 11,
    borderRadius: 999,
    shadowColor: "#0F2B46",
    shadowOpacity: 0.24,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 5 },
    elevation: 8,
  },
  popupPanel: {
    position: "absolute",
    right: 16,
    bottom: 124,
    zIndex: 65,
    width: 370,
    maxWidth: "92%",
    height: 490,
    maxHeight: "76%",
    backgroundColor: COLORS.card,
    borderRadius: 20,
    borderWidth: 1,
    borderColor: COLORS.border,
    overflow: "hidden",
    shadowColor: "#0F2B46",
    shadowOpacity: 0.22,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 8 },
    elevation: 10,
  },
  popupHeader: {
    backgroundColor: COLORS.navy,
    paddingHorizontal: 14,
    paddingVertical: 12,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  closeBtn: {
    width: 30,
    height: 30,
    borderRadius: 15,
    backgroundColor: "rgba(255,255,255,0.14)",
    alignItems: "center",
    justifyContent: "center",
  },
  promptStrip: {
    backgroundColor: COLORS.surfaceSoft,
    paddingHorizontal: 10,
    paddingVertical: 8,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  quickChip: {
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    paddingHorizontal: 9,
    paddingVertical: 4,
    borderRadius: 999,
  },
  messagesScroll: {
    flex: 1,
    backgroundColor: COLORS.bg,
  },
  bubbleGuest: {
    alignSelf: "flex-end",
    backgroundColor: COLORS.navy,
    paddingHorizontal: 11,
    paddingVertical: 8,
    borderRadius: 12,
    maxWidth: "85%",
  },
  bubbleBot: {
    alignSelf: "flex-start",
    backgroundColor: COLORS.tealSoft,
    paddingHorizontal: 11,
    paddingVertical: 8,
    borderRadius: 12,
    maxWidth: "88%",
  },
  inputRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    padding: 10,
    backgroundColor: COLORS.card,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
});

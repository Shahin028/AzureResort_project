import React, { useCallback, useEffect, useRef, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { COLORS, formatMoney, getRoomStatusTone, sharedStyles } from "../../shared/theme";
import { SectionHeroCard } from "../../shared/SectionHeroCard";
import {
  GAMES_HERO_IMAGE,
  KITCHEN_HERO_IMAGE,
  OCEAN_SUITE_IMAGE,
  REPAIR_HERO_IMAGE,
} from "../../shared/staysCatalog";
import { MfeProps } from "../../shared/types";

export type StaffBoardTab = "HOUSEKEEPING" | "KITCHEN" | "SERVICES" | "GAMES_POOL";

interface RoomSummary {
  id: string;
  roomNumber: string;
  roomType: string;
  status: string;
  isBooked?: boolean;
  bookingId?: string | null;
  bookingRef?: string | null;
  guestName?: string | null;
  guestEmail?: string | null;
  guestPhone?: string | null;
  bookingDates?: string | null;
  futureBookingDates?: string | null;
}

interface TaskItem {
  id: string;
  taskType: string;
  priorityScore: number;
  status: string;
  notes?: string | null;
  roomId?: string | null;
  roomNumber?: string | null;
  roomStatus?: string | null;
  bookingRef?: string | null;
  guestEta?: string | null;
  assignedStaffName?: string | null;
}

interface OrderItem {
  id: string;
  menuItemName: string;
  quantity: number;
}

interface KitchenOrder {
  id: string;
  roomNumber: string;
  status: string;
  totalCents: number;
  assignedStaffName?: string | null;
  createdAt: string;
  items: OrderItem[];
}

interface MenuItem {
  id: string;
  name: string;
  category: string;
  inStock: boolean;
}

interface ServiceTicket {
  id: string;
  bookingId: string;
  roomNumber: string;
  category: string;
  description: string;
  status: string;
  assignedStaffName?: string | null;
  createdAt: string;
}

interface SlotReservation {
  id: string;
  guestName: string;
  roomNumber?: string | null;
  bookingRef?: string | null;
  guestsCount: number;
}

interface StaffFacilitySlot {
  id: string;
  startTime: string;
  endTime: string;
  bookedCount: number;
  capacity: number;
  reservations?: SlotReservation[];
}

interface StaffFacility {
  id: string;
  slug: string;
  name: string;
  category: string;
  liveStatus: string;
  occupancyPct: number;
  slots: StaffFacilitySlot[];
}

interface StaffMfeProps extends MfeProps {
  activeBoard?: StaffBoardTab;
}

function todayIsoDate(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function HousekeepingBoardMfe({
  graphqlRequest,
  lastWsEvent,
  onNotify,
  activeBoard,
}: StaffMfeProps) {
  const [internalTab, setInternalTab] = useState<StaffBoardTab>("HOUSEKEEPING");
  const tab = activeBoard ?? internalTab;

  const [rooms, setRooms] = useState<RoomSummary[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [orders, setOrders] = useState<KitchenOrder[]>([]);
  const [menuItems, setMenuItems] = useState<MenuItem[]>([]);
  const [tickets, setTickets] = useState<ServiceTicket[]>([]);
  const [facilities, setFacilities] = useState<StaffFacility[]>([]);
  const [alertBanner, setAlertBanner] = useState<string | null>(null);
  const [stayFilter, setStayFilter] = useState<"ALL" | "OCCUPIED" | "RESERVED">("ALL");
  const [releasingBookingId, setReleasingBookingId] = useState<string | null>(null);
  const wsRefreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadBoards = useCallback(
    async (targetBoard: StaffBoardTab = tab) => {
      try {
        if (targetBoard === "HOUSEKEEPING") {
          const data = await graphqlRequest<{
            rooms: RoomSummary[];
            housekeepingBoard: TaskItem[];
          }>(
            `query {
              rooms { id roomNumber roomType status isBooked bookingId bookingRef guestName guestEmail guestPhone bookingDates futureBookingDates }
              housekeepingBoard {
                id taskType priorityScore status notes roomId roomNumber roomStatus bookingRef guestEta assignedStaffName
              }
            }`,
          );
          setRooms(data.rooms);
          setTasks(data.housekeepingBoard);
        } else if (targetBoard === "KITCHEN") {
          const data = await graphqlRequest<{
            kitchenQueue: KitchenOrder[];
            menuItems: MenuItem[];
          }>(
            `query {
              kitchenQueue {
                id roomNumber status totalCents assignedStaffName createdAt
                items { id menuItemName quantity }
              }
              menuItems(includeOutOfStock: true) {
                id name category inStock
              }
            }`,
          );
          setOrders(data.kitchenQueue);
          setMenuItems(data.menuItems);
        } else if (targetBoard === "SERVICES") {
          const data = await graphqlRequest<{ serviceRequests: ServiceTicket[] }>(
            `query {
              serviceRequests {
                id bookingId roomNumber category description status assignedStaffName createdAt
              }
            }`,
          );
          setTickets(data.serviceRequests.filter((t) => t.status !== "DONE"));
        } else if (targetBoard === "GAMES_POOL") {
          const data = await graphqlRequest<{ facilities: StaffFacility[] }>(
            `query($today: Date!) {
              facilities(slotDate: $today) {
                id slug name category liveStatus occupancyPct
                slots {
                  id startTime endTime bookedCount capacity
                  reservations { id guestName roomNumber bookingRef guestsCount }
                }
              }
            }`,
            { today: todayIsoDate() },
          );
          setFacilities(data.facilities);
        }
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "Failed loading staff board", "error");
      }
    },
    [graphqlRequest, onNotify, tab],
  );

  useEffect(() => {
    void loadBoards(tab);
  }, [loadBoards, tab]);

  useEffect(() => {
    if (!lastWsEvent) return;
    if (lastWsEvent.type === "alert_firing") {
      if (lastWsEvent.status === "resolved") {
        setAlertBanner(null);
      } else {
        const alertsList = Array.isArray(lastWsEvent.alerts)
          ? (lastWsEvent.alerts as Array<{ annotations?: { summary?: string; description?: string }; labels?: { alertname?: string } }>)
          : [];
        const details = alertsList
          .map((a) => a.annotations?.summary || a.labels?.alertname || "Alert")
          .filter(Boolean)
          .join(" | ");
        setAlertBanner(details ? `ALERT FIRING: ${details}` : "OPERATIONAL ALERT FIRING");
      }
      return;
    }

    const relevantToTab: Record<StaffBoardTab, string[]> = {
      HOUSEKEEPING: ["room_status_changed", "housekeeping_priority"],
      KITCHEN: ["dining_order_placed", "dining_order_status", "menu_stock_changed"],
      SERVICES: ["service_requested", "service_status"],
      GAMES_POOL: ["amenity_booked", "amenity_capacity_changed"],
    };
    if (relevantToTab[tab].includes(lastWsEvent.type)) {
      if (wsRefreshTimerRef.current) clearTimeout(wsRefreshTimerRef.current);
      wsRefreshTimerRef.current = setTimeout(() => {
        void loadBoards(tab);
      }, 250);
    }
  }, [lastWsEvent, loadBoards, tab]);

  useEffect(() => {
    return () => {
      if (wsRefreshTimerRef.current) clearTimeout(wsRefreshTimerRef.current);
    };
  }, []);

  const setRoomStatus = async (roomId: string, status: string, roomNumber?: string | null) => {
    try {
      setRooms((prev) => prev.map((r) => (r.id === roomId ? { ...r, status } : r)));
      setTasks((prev) =>
        status === "CLEAN"
          ? prev.filter((t) => t.roomId !== roomId)
          : prev.map((t) =>
              t.roomId === roomId
                ? {
                    ...t,
                    roomStatus: status,
                    status:
                      status === "CLEANING" || status === "PRE_CHECK"
                        ? "IN_PROGRESS"
                        : t.status,
                  }
                : t,
            ),
      );
      await graphqlRequest(
        `mutation($roomId: UUID!, $status: String!) {
          updateRoomStatus(roomId: $roomId, status: $status) { id status }
        }`,
        { roomId, status },
      );
      void loadBoards("HOUSEKEEPING");
      onNotify(`Room ${roomNumber ?? ""} marked ${status}`, "success");
    } catch (err) {
      void loadBoards("HOUSEKEEPING");
      onNotify(err instanceof Error ? err.message : "Update failed", "error");
    }
  };

  const releaseBooking = async (bookingId: string, roomNumber: string) => {
    if (releasingBookingId === bookingId) return;
    setReleasingBookingId(bookingId);
    try {
      await graphqlRequest(
        `mutation($bookingId: UUID!, $paymentMethod: String) {
          checkoutGuest(bookingId: $bookingId, paymentMethod: $paymentMethod) {
            bookingId
            roomNumber
            roomStatus
          }
        }`,
        { bookingId, paymentMethod: "DESK_SETTLED" },
      );
      await loadBoards("HOUSEKEEPING");
      onNotify(`Room ${roomNumber} checked out & queued for turnover cleaning.`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Checkout failed", "error");
    } finally {
      setReleasingBookingId((prev) => (prev === bookingId ? null : prev));
    }
  };

  const advanceOrder = async (orderId: string, status: string) => {
    try {
      setOrders((prev) =>
        status === "DELIVERED"
          ? prev.filter((o) => o.id !== orderId)
          : prev.map((o) => (o.id === orderId ? { ...o, status } : o)),
      );
      await graphqlRequest(
        `mutation($orderId: UUID!, $status: String!) {
          updateOrderStatus(orderId: $orderId, status: $status) { id status }
        }`,
        { orderId, status },
      );
      void loadBoards("KITCHEN");
      onNotify(`Order moved to ${status}`, "success");
    } catch (err) {
      void loadBoards("KITCHEN");
      onNotify(err instanceof Error ? err.message : "Order update failed", "error");
    }
  };

  const toggleStock = async (item: MenuItem) => {
    try {
      const nextStock = !item.inStock;
      setMenuItems((prev) => prev.map((m) => (m.id === item.id ? { ...m, inStock: nextStock } : m)));
      await graphqlRequest(
        `mutation($id: UUID!, $inStock: Boolean!) {
          toggleMenuItemStock(menuItemId: $id, inStock: $inStock) { id inStock }
        }`,
        { id: item.id, inStock: nextStock },
      );
      onNotify(`${item.name} is now ${nextStock ? "In Stock" : "Out of Stock"}`, "info");
    } catch (err) {
      void loadBoards("KITCHEN");
      onNotify(err instanceof Error ? err.message : "Stock update failed", "error");
    }
  };

  const updateTicketStatus = async (requestId: string, status: string) => {
    try {
      setTickets((prev) =>
        status === "DONE"
          ? prev.filter((t) => t.id !== requestId)
          : prev.map((t) => (t.id === requestId ? { ...t, status } : t)),
      );
      await graphqlRequest(
        `mutation($requestId: String!, $status: String!) {
          updateServiceRequestStatus(requestId: $requestId, status: $status) { id status }
        }`,
        { requestId, status },
      );
      void loadBoards("SERVICES");
      onNotify(`Ticket updated to ${status}`, "success");
    } catch (err) {
      void loadBoards("SERVICES");
      onNotify(err instanceof Error ? err.message : "Ticket update failed", "error");
    }
  };

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      {alertBanner && (
        <View style={[sharedStyles.card, { backgroundColor: COLORS.redSoft, borderColor: COLORS.red }]}>
          <View style={sharedStyles.rowBetween}>
            <Text style={{ color: COLORS.red, fontWeight: "800", flex: 1 }}>{alertBanner}</Text>
            <Pressable onPress={() => setAlertBanner(null)}>
              <Text style={{ color: COLORS.red, fontWeight: "700" }}>Dismiss</Text>
            </Pressable>
          </View>
        </View>
      )}

      {/* Optional inline switcher if not controlled by parent Staff App bottom tabs */}
      {!activeBoard && (
        <View style={sharedStyles.rowWrap}>
          {(
            [
              { key: "HOUSEKEEPING", label: `Rooms (${tasks.length})` },
              { key: "KITCHEN", label: `Kitchen (${orders.length})` },
              { key: "SERVICES", label: `Requests (${tickets.filter((t) => t.status !== "DONE").length})` },
              { key: "GAMES_POOL", label: `Games & Pool (${facilities.length})` },
            ] as const
          ).map((t) => (
            <Pressable
              key={t.key}
              onPress={() => setInternalTab(t.key)}
              style={[
                sharedStyles.badge,
                {
                  paddingVertical: 8,
                  paddingHorizontal: 12,
                  backgroundColor: tab === t.key ? COLORS.navy : COLORS.card,
                  borderWidth: 1,
                  borderColor: COLORS.border,
                },
              ]}
            >
              <Text style={[sharedStyles.badgeText, { color: tab === t.key ? "#FFF" : COLORS.text }]}>
                {t.label}
              </Text>
            </Pressable>
          ))}
        </View>
      )}

      {tab === "HOUSEKEEPING" && (
        <>
          <SectionHeroCard
            image={OCEAN_SUITE_IMAGE}
            eyebrow="HOUSEKEEPING & FRONT DESK"
            title="Suites, Turnover & Occupants"
            subtitle="Live room readiness, arrival pre-checks, and instant digital key activation."
            actionLabel="Refresh"
            onAction={() => void loadBoards()}
          />
          <View style={sharedStyles.card}>
            <View style={sharedStyles.rowBetween}>
              <View style={{ gap: 2 }}>
                <Text style={sharedStyles.subheading}>All Rooms Snapshot ({rooms.length})</Text>
                <Text style={{ fontSize: 11, color: COLORS.muted }}>
                  {rooms.filter((r) => r.status === "OCCUPIED").length} Occupied •{" "}
                  {rooms.filter((r) => r.status !== "OCCUPIED" && r.isBooked).length} Reserved •{" "}
                  {rooms.filter((r) => !r.isBooked && (r.status === "DIRTY" || r.status === "CLEANING" || r.status === "PRE_CHECK")).length} Turnover •{" "}
                  {rooms.filter((r) => r.status === "CLEAN" && !r.isBooked).length} Available
                  {rooms.some((r) => Boolean(r.futureBookingDates))
                    ? ` • ${rooms.filter((r) => Boolean(r.futureBookingDates)).length} Booked Later`
                    : ""}
                </Text>
              </View>
              <Pressable onPress={() => void loadBoards()}>
                <Text style={{ color: COLORS.teal, fontWeight: "700" }}>Refresh</Text>
              </Pressable>
            </View>
            <View style={[sharedStyles.rowWrap, { gap: 10 }]}>
              {(["DIRTY", "CLEANING", "PRE_CHECK", "CLEAN", "RESERVED", "OCCUPIED"] as const).map((st) => {
                const tone = getRoomStatusTone(st);
                return (
                  <View key={st} style={{ flexDirection: "row", alignItems: "center", gap: 5 }}>
                    <View
                      style={{
                        width: 9,
                        height: 9,
                        borderRadius: 999,
                        backgroundColor: tone.fg,
                      }}
                    />
                    <Text style={{ fontSize: 11, fontWeight: "700", color: tone.fg }}>
                      {tone.label}
                    </Text>
                  </View>
                );
              })}
            </View>
            <View style={sharedStyles.rowWrap}>
              {rooms.map((r) => {
                const displayStatus =
                  r.status === "CLEAN" && r.isBooked ? "RESERVED" : r.status;
                const tone = getRoomStatusTone(displayStatus);
                return (
                  <View
                    key={r.id}
                    style={[
                      sharedStyles.badge,
                      {
                        backgroundColor: tone.bg,
                        borderWidth: 1,
                        borderColor: tone.border,
                      },
                    ]}
                  >
                    <Text style={{ fontSize: 11, fontWeight: "700", color: tone.fg }}>
                      {r.roomNumber} · {r.roomType.slice(0, 3)}: {tone.label}
                      {r.futureBookingDates ? ` • Later ${r.futureBookingDates.slice(5, 10)}` : ""}
                    </Text>
                  </View>
                );
              })}
            </View>
          </View>

          {rooms.some((r) => Boolean(r.bookingId)) && (
            <View style={sharedStyles.card}>
              <View style={sharedStyles.rowBetween}>
                <View>
                  <Text style={sharedStyles.eyebrow}>FRONT DESK • OCCUPANTS & RESERVATIONS</Text>
                  <Text style={sharedStyles.subheading}>
                    Who Occupied / Reserved ({rooms.filter((r) => Boolean(r.bookingId)).length})
                  </Text>
                </View>
                <View style={sharedStyles.rowWrap}>
                  {(
                    [
                      { key: "ALL", label: "All" },
                      {
                        key: "OCCUPIED",
                        label: `Occupied (${rooms.filter((r) => Boolean(r.bookingId) && r.status === "OCCUPIED").length})`,
                      },
                      {
                        key: "RESERVED",
                        label: `Reserved (${rooms.filter((r) => Boolean(r.bookingId) && r.status !== "OCCUPIED").length})`,
                      },
                    ] as const
                  ).map((opt) => (
                    <Pressable
                      key={opt.key}
                      onPress={() => setStayFilter(opt.key)}
                      style={[
                        sharedStyles.badge,
                        {
                          backgroundColor: stayFilter === opt.key ? COLORS.navy : COLORS.surfaceSoft,
                          borderWidth: 1,
                          borderColor: stayFilter === opt.key ? COLORS.navy : COLORS.border,
                        },
                      ]}
                    >
                      <Text
                        style={[
                          sharedStyles.badgeText,
                          { color: stayFilter === opt.key ? "#FFF" : COLORS.navy },
                        ]}
                      >
                        {opt.label}
                      </Text>
                    </Pressable>
                  ))}
                </View>
              </View>
              <View style={{ gap: 8 }}>
                {rooms
                  .filter((r) => {
                    if (!r.bookingId) return false;
                    if (stayFilter === "OCCUPIED") return r.status === "OCCUPIED";
                    if (stayFilter === "RESERVED") return r.status !== "OCCUPIED";
                    return true;
                  })
                  .map((r) => {
                    const displayStatus =
                      r.status === "CLEAN" && r.isBooked ? "RESERVED" : r.status;
                    const tone = getRoomStatusTone(displayStatus);
                    const contactLine = [r.guestPhone, r.guestEmail].filter(Boolean).join(" • ");
                    return (
                      <View
                        key={`stay-${r.id}-${r.bookingId}`}
                        style={[sharedStyles.softPanel, sharedStyles.rowBetween]}
                      >
                        <View style={{ flex: 1, gap: 2 }}>
                          <Text style={{ fontSize: 13, fontWeight: "700", color: COLORS.navy }}>
                            Room {r.roomNumber} • {r.guestName || "Guest"} ({r.bookingRef})
                          </Text>
                          <Text style={{ fontSize: 11, color: COLORS.muted }}>
                            {r.bookingDates || "Active stay"} •{" "}
                            <Text style={{ color: tone.fg, fontWeight: "700" }}>{tone.label}</Text>
                          </Text>
                          {contactLine ? (
                            <Text style={{ fontSize: 11, color: COLORS.muted }}>{contactLine}</Text>
                          ) : null}
                        </View>
                        <Pressable
                          disabled={releasingBookingId === r.bookingId}
                          onPress={() => void releaseBooking(r.bookingId!, r.roomNumber)}
                          style={[
                            sharedStyles.btnOutline,
                            {
                              paddingHorizontal: 12,
                              paddingVertical: 7,
                              opacity: releasingBookingId === r.bookingId ? 0.5 : 1,
                            },
                          ]}
                        >
                          <Text style={[sharedStyles.btnTextDark, { fontSize: 11 }]}>
                            {releasingBookingId === r.bookingId ? "Releasing..." : "Check Out / Release"}
                          </Text>
                        </Pressable>
                      </View>
                    );
                  })}
              </View>
            </View>
          )}

          {tasks.length === 0 ? (
            <View style={sharedStyles.card}>
              <Text style={sharedStyles.muted}>All rooms clean! No pending housekeeping tasks.</Text>
            </View>
          ) : (
            tasks.map((task) => {
              const taskTone = getRoomStatusTone(task.roomStatus || task.status);
              return (
            <View key={task.id} style={sharedStyles.card}>
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.heading}>
                  Room {task.roomNumber || "?"} • Priority {task.priorityScore}
                </Text>
                <View
                  style={[
                    sharedStyles.badge,
                    {
                      backgroundColor: taskTone.bg,
                      borderWidth: 1,
                      borderColor: taskTone.border,
                    },
                  ]}
                >
                  <Text style={[sharedStyles.badgeText, { color: taskTone.fg }]}>
                    {taskTone.label}
                  </Text>
                </View>
              </View>
              <Text style={sharedStyles.muted}>
                {task.taskType} • Assigned: {task.assignedStaffName || "Unassigned"}
                {task.bookingRef ? ` • ${task.bookingRef}` : ""}
              </Text>
              {task.guestEta && (
                <Text style={{ fontSize: 12, color: COLORS.navy, fontWeight: "600" }}>
                  Guest ETA: {new Date(task.guestEta).toLocaleTimeString()}
                </Text>
              )}
              {task.notes && <Text style={sharedStyles.muted}>{task.notes}</Text>}

              {task.roomId && (
                <View style={sharedStyles.rowWrap}>
                  {task.taskType === "PRE_CHECKIN" ? (
                    <Pressable
                      onPress={() => void setRoomStatus(task.roomId!, "PRE_CHECK", task.roomNumber)}
                      style={sharedStyles.btnOutline}
                    >
                      <Text style={sharedStyles.btnTextDark}>Start Pre-Check</Text>
                    </Pressable>
                  ) : (
                    <Pressable
                      onPress={() => void setRoomStatus(task.roomId!, "CLEANING", task.roomNumber)}
                      style={sharedStyles.btnOutline}
                    >
                      <Text style={sharedStyles.btnTextDark}>Start Cleaning</Text>
                    </Pressable>
                  )}
                  <Pressable
                    onPress={() => void setRoomStatus(task.roomId!, "CLEAN", task.roomNumber)}
                    style={[sharedStyles.btnTeal, { flex: 1 }]}
                  >
                    <Text style={sharedStyles.btnTextLight}>Mark CLEANED ✓ (Push Key)</Text>
                  </Pressable>
                </View>
              )}
            </View>
              );
            }))}
        </>
      )}

      {tab === "KITCHEN" && (
        <>
          <SectionHeroCard
            image={KITCHEN_HERO_IMAGE}
            eyebrow="AZURE & OAK CULINARY"
            title="Kitchen & In-Room Dining Queue"
            subtitle="Live guest orders, chef preparation stages, and Redis menu stock control."
            actionLabel="Refresh"
            onAction={() => void loadBoards()}
          />
          {orders.length === 0 ? (
            <View style={sharedStyles.card}>
              <Text style={sharedStyles.muted}>No active food/beverage orders in kitchen queue.</Text>
            </View>
          ) : (
            orders.map((order) => (
              <View key={order.id} style={sharedStyles.card}>
                <View style={sharedStyles.rowBetween}>
                  <Text style={sharedStyles.heading}>
                    Room {order.roomNumber} • {formatMoney(order.totalCents)}
                  </Text>
                  <View style={[sharedStyles.badge, { backgroundColor: COLORS.amberSoft }]}>
                    <Text style={[sharedStyles.badgeText, { color: COLORS.amber }]}>
                      {order.status}
                    </Text>
                  </View>
                </View>
                <Text style={sharedStyles.muted}>
                  Assigned Chef: {order.assignedStaffName || "Auto-assigning"}
                </Text>
                {order.items.map((it) => (
                  <Text key={it.id} style={sharedStyles.muted}>
                    {it.quantity}× {it.menuItemName}
                  </Text>
                ))}
                <View style={sharedStyles.rowWrap}>
                  {order.status === "PLACED" && (
                    <Pressable
                      onPress={() => void advanceOrder(order.id, "PREPARING")}
                      style={sharedStyles.btnPrimary}
                    >
                      <Text style={sharedStyles.btnTextLight}>Accept & Prepare</Text>
                    </Pressable>
                  )}
                  {order.status === "PREPARING" && (
                    <Pressable
                      onPress={() => void advanceOrder(order.id, "OUT_FOR_DELIVERY")}
                      style={sharedStyles.btnPrimary}
                    >
                      <Text style={sharedStyles.btnTextLight}>Out for Delivery</Text>
                    </Pressable>
                  )}
                  {order.status !== "DELIVERED" && (
                    <Pressable
                      onPress={() => void advanceOrder(order.id, "DELIVERED")}
                      style={sharedStyles.btnTeal}
                    >
                      <Text style={sharedStyles.btnTextLight}>Mark Delivered ✓</Text>
                    </Pressable>
                  )}
                </View>
              </View>
            ))
          )}

          <View style={sharedStyles.card}>
            <Text style={sharedStyles.subheading}>Food & Beverage Stock Control (Redis Live Sync)</Text>
            {menuItems.map((m) => (
              <View key={m.id} style={sharedStyles.rowBetween}>
                <Text style={{ flex: 1, fontSize: 13, color: COLORS.text }}>
                  {m.name} ({m.category})
                </Text>
                <Pressable
                  onPress={() => void toggleStock(m)}
                  style={[
                    sharedStyles.badge,
                    { backgroundColor: m.inStock ? COLORS.greenSoft : COLORS.redSoft },
                  ]}
                >
                  <Text
                    style={[
                      sharedStyles.badgeText,
                      { color: m.inStock ? COLORS.green : COLORS.red },
                    ]}
                  >
                    {m.inStock ? "In Stock" : "Out of Stock"}
                  </Text>
                </Pressable>
              </View>
            ))}
          </View>
        </>
      )}

      {tab === "SERVICES" && (
        <>
          <SectionHeroCard
            image={REPAIR_HERO_IMAGE}
            eyebrow="ENGINEERING & ROOM CARE"
            title="Towels, Pillows & Maintenance"
            subtitle="Live guest comfort requests and room repair dispatches across the property."
            actionLabel="Refresh"
            onAction={() => void loadBoards()}
          />
          {tickets.length === 0 ? (
            <View style={sharedStyles.card}>
              <Text style={sharedStyles.muted}>No service requests right now.</Text>
            </View>
          ) : (
            tickets.map((t) => (
              <View key={t.id} style={sharedStyles.card}>
                <View style={sharedStyles.rowBetween}>
                  <Text style={sharedStyles.heading}>
                    Room {t.roomNumber} • {t.category}
                  </Text>
                  <View
                    style={[
                      sharedStyles.badge,
                      {
                        backgroundColor:
                          t.status === "DONE"
                            ? COLORS.greenSoft
                            : t.status === "OPEN"
                              ? COLORS.redSoft
                              : COLORS.tealSoft,
                      },
                    ]}
                  >
                    <Text
                      style={[
                        sharedStyles.badgeText,
                        {
                          color:
                            t.status === "DONE"
                              ? COLORS.green
                              : t.status === "OPEN"
                                ? COLORS.red
                                : COLORS.teal,
                        },
                      ]}
                    >
                      {t.status}
                    </Text>
                  </View>
                </View>
                <Text style={{ fontSize: 13, color: COLORS.text }}>{t.description}</Text>
                <Text style={sharedStyles.muted}>
                  Assigned: {t.assignedStaffName || "Unassigned"} •{" "}
                  {new Date(t.createdAt).toLocaleTimeString()}
                </Text>
                {t.status !== "DONE" && (
                  <View style={sharedStyles.rowWrap}>
                    <Pressable
                      onPress={() => void updateTicketStatus(t.id, "IN_PROGRESS")}
                      style={sharedStyles.btnOutline}
                    >
                      <Text style={sharedStyles.btnTextDark}>In Progress</Text>
                    </Pressable>
                    <Pressable
                      onPress={() => void updateTicketStatus(t.id, "DONE")}
                      style={sharedStyles.btnTeal}
                    >
                      <Text style={sharedStyles.btnTextLight}>Mark Done ✓</Text>
                    </Pressable>
                  </View>
                )}
              </View>
            ))
          )}
        </>
      )}

      {tab === "GAMES_POOL" && (
        <>
          <SectionHeroCard
            image={GAMES_HERO_IMAGE}
            eyebrow="CLUB PAVILION & WELLNESS"
            title="Games, Courts, Pool & Spa"
            subtitle="Live capacity, time-slot occupancy, and reserving member rosters for staff prep."
            actionLabel="Refresh"
            onAction={() => void loadBoards()}
          />
          {facilities.map((fac) => {
            const bookedSlots = fac.slots.filter((s) => s.bookedCount > 0);
            const isBusy = fac.liveStatus === "Busy" || fac.occupancyPct >= 90;
            return (
              <View key={fac.id} style={sharedStyles.card}>
                <View style={sharedStyles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={sharedStyles.subheading}>{fac.name}</Text>
                    <Text style={sharedStyles.muted}>{fac.category}</Text>
                  </View>
                  <View
                    style={[
                      sharedStyles.badge,
                      { backgroundColor: isBusy ? COLORS.redSoft : COLORS.greenSoft },
                    ]}
                  >
                    <Text
                      style={[
                        sharedStyles.badgeText,
                        { color: isBusy ? COLORS.red : COLORS.green },
                      ]}
                    >
                      {fac.liveStatus} ({fac.occupancyPct}%)
                    </Text>
                  </View>
                </View>
                {bookedSlots.length === 0 ? (
                  <Text style={sharedStyles.muted}>No guest reservations booked yet today.</Text>
                ) : (
                  <View style={{ gap: 8 }}>
                    {bookedSlots.map((s) => {
                      const ratioHigh = s.bookedCount / s.capacity >= 0.9;
                      const slotRes = s.reservations || [];
                      return (
                        <View
                          key={s.id}
                          style={[
                            sharedStyles.softPanel,
                            {
                              backgroundColor: ratioHigh ? COLORS.redSoft : COLORS.tealSoft,
                              gap: 4,
                            },
                          ]}
                        >
                          <View style={sharedStyles.rowBetween}>
                            <Text
                              style={{
                                fontSize: 12,
                                fontWeight: "700",
                                color: ratioHigh ? COLORS.red : COLORS.navy,
                              }}
                            >
                              Slot {s.startTime.slice(0, 5)}–{s.endTime.slice(0, 5)}
                            </Text>
                            <Text
                              style={{
                                fontSize: 12,
                                fontWeight: "700",
                                color: ratioHigh ? COLORS.red : COLORS.teal,
                              }}
                            >
                              {s.bookedCount} / {s.capacity} members
                            </Text>
                          </View>
                          {slotRes.length > 0 ? (
                            slotRes.map((res) => (
                              <Text key={res.id} style={{ fontSize: 12, color: COLORS.navy }}>
                                • {res.guestName}
                                {res.roomNumber ? ` (Room ${res.roomNumber})` : ""} — {res.guestsCount}{" "}
                                {res.guestsCount === 1 ? "member" : "members"}
                              </Text>
                            ))
                          ) : (
                            <Text style={{ fontSize: 11, color: COLORS.muted }}>
                              {s.bookedCount} member{s.bookedCount === 1 ? "" : "s"} reserved
                            </Text>
                          )}
                        </View>
                      );
                    })}
                  </View>
                )}
              </View>
            );
          })}
        </>
      )}
    </ScrollView>
  );
}

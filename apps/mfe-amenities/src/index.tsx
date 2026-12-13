import React, { useCallback, useEffect, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { COLORS, formatMoney, sharedStyles } from "../../shared/theme";
import { SectionHeroCard } from "../../shared/SectionHeroCard";
import { GAMES_HERO_IMAGE, KITCHEN_HERO_IMAGE } from "../../shared/staysCatalog";
import { MfeProps } from "../../shared/types";

interface MenuItem {
  id: string;
  name: string;
  category: string;
  description: string;
  priceCents: number;
  dietaryTags: string[];
  inStock: boolean;
}

interface SlotReservationRef {
  id: string;
  bookingRef?: string | null;
  guestsCount: number;
}

interface SlotItem {
  id: string;
  slotDate: string;
  startTime: string;
  endTime: string;
  bookedCount: number;
  capacity: number;
  availableSpots: number;
  reservations?: SlotReservationRef[];
}

interface FacilityItem {
  id: string;
  slug: string;
  name: string;
  category: string;
  capacity: number;
  priceCents: number;
  liveStatus: string;
  occupancyPct: number;
  slots: SlotItem[];
}

interface BookedAmenity {
  id: string;
  slotId: string;
  facilitySlug: string;
  facilityName: string;
  slotDate: string;
  startTime: string;
  endTime: string;
  guestsCount: number;
  status: string;
}

const MENU_CATS = ["ALL", "BREAKFAST", "SNACKS", "BEVERAGES", "MAIN_COURSE", "DESSERTS"];

function localIsoDate(offsetDays = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function AmenitiesDiningMfe({
  graphqlRequest,
  stay,
  refreshStay,
  lastWsEvent,
  onNotify,
}: MfeProps) {
  const [section, setSection] = useState<"DINING" | "AMENITIES">("DINING");
  const [menuCat, setMenuCat] = useState("ALL");
  const [menu, setMenu] = useState<MenuItem[]>([]);
  const [cart, setCart] = useState<Record<string, number>>({});

  const [dayOffset, setDayOffset] = useState<0 | 1>(0);
  const [selectedBookingSlot, setSelectedBookingSlot] = useState<{
    fac: FacilityItem;
    slot: SlotItem;
  } | null>(null);
  const [playersInput, setPlayersInput] = useState<string>("1");
  const [facilities, setFacilities] = useState<FacilityItem[]>([]);
  const [myBookings, setMyBookings] = useState<BookedAmenity[]>([]);
  const [rescheduleTargetId, setRescheduleTargetId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const selectedDate = localIsoDate(dayOffset);

  const loadData = useCallback(async () => {
    try {
      const data = await graphqlRequest<{
        menuItems: MenuItem[];
        facilities: FacilityItem[];
      }>(
        `query($slotDate: Date!) {
          menuItems {
            id name category description priceCents dietaryTags inStock
          }
          facilities(slotDate: $slotDate) {
            id slug name category capacity priceCents liveStatus occupancyPct
            slots {
              id slotDate startTime endTime bookedCount capacity availableSpots
              reservations { id bookingRef guestsCount }
            }
          }
        }`,
        { slotDate: selectedDate },
      );
      setMenu(data.menuItems);
      setFacilities(data.facilities);
      if (stay?.bookingRef) {
        const syncedBookings: BookedAmenity[] = [];
        for (const fac of data.facilities) {
          for (const slot of fac.slots) {
            for (const res of slot.reservations || []) {
              if (res.bookingRef === stay.bookingRef) {
                syncedBookings.push({
                  id: res.id,
                  slotId: slot.id,
                  facilitySlug: fac.slug,
                  facilityName: fac.name,
                  slotDate: slot.slotDate,
                  startTime: slot.startTime,
                  endTime: slot.endTime,
                  guestsCount: res.guestsCount,
                  status: "BOOKED",
                });
              }
            }
          }
        }
        setMyBookings(syncedBookings);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed loading dining & amenities", "error");
    }
  }, [graphqlRequest, onNotify, selectedDate, stay?.bookingRef]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (!lastWsEvent) return;
    if (
      [
        "menu_stock_changed",
        "dining_order_status",
        "amenity_booked",
        "amenity_capacity_changed",
      ].includes(lastWsEvent.type)
    ) {
      void loadData();
    }
  }, [lastWsEvent, loadData]);

  const addToCart = (id: string) => {
    setCart((prev) => ({ ...prev, [id]: (prev[id] || 0) + 1 }));
  };

  const removeFromCart = (id: string) => {
    setCart((prev) => {
      const next = { ...prev };
      if ((next[id] || 0) <= 1) delete next[id];
      else next[id] -= 1;
      return next;
    });
  };

  const cartEntries = Object.entries(cart)
    .map(([id, qty]) => ({ item: menu.find((m) => m.id === id), qty }))
    .filter((x): x is { item: MenuItem; qty: number } => Boolean(x.item));

  const cartTotalCents = cartEntries.reduce(
    (sum, entry) => sum + entry.item.priceCents * entry.qty,
    0,
  );

  const placeOrder = async () => {
    if (!stay || cartEntries.length === 0) return;
    setBusy(true);
    try {
      await graphqlRequest(
        `mutation($input: PlaceOrderInput!) {
          placeDiningOrder(input: $input) { id status totalCents }
        }`,
        {
          input: {
            bookingId: stay.bookingId,
            guestId: stay.guest.id,
            roomNumber: stay.room.roomNumber,
            items: cartEntries.map((e) => ({ menuItemId: e.item.id, quantity: e.qty })),
          },
        },
      );
      setCart({});
      void refreshStay();
      onNotify("Order placed! Sent live to kitchen & added to your folio.", "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Order failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const selectSlotForPartySize = (fac: FacilityItem, slot: SlotItem) => {
    setSelectedBookingSlot({ fac, slot });
    if (rescheduleTargetId) {
      const existing = myBookings.find((b) => b.id === rescheduleTargetId);
      const initCount = Math.min(existing?.guestsCount || 1, slot.availableSpots || fac.capacity);
      setPlayersInput(String(Math.max(1, initCount)));
    } else {
      setPlayersInput("1");
    }
  };

  const getSelectedPlayersValidation = (fac: FacilityItem, slot: SlotItem) => {
    const maxAllowed = Math.min(fac.capacity, slot.availableSpots);
    const parsed = parseInt(playersInput.trim(), 10);
    if (!playersInput.trim() || Number.isNaN(parsed) || parsed < 1) {
      return { count: 1, maxAllowed, valid: false, error: `Enter 1 to ${maxAllowed}` };
    }
    if (parsed > fac.capacity) {
      return {
        count: parsed,
        maxAllowed,
        valid: false,
        error: `Max ${fac.capacity} members allowed for ${fac.name}`,
      };
    }
    if (parsed > slot.availableSpots) {
      return {
        count: parsed,
        maxAllowed,
        valid: false,
        error: `Only ${slot.availableSpots} spots left in this slot`,
      };
    }
    return { count: parsed, maxAllowed, valid: true, error: null };
  };

  const confirmSelectedSlotBooking = async () => {
    if (!stay || !selectedBookingSlot) return;
    const { fac, slot } = selectedBookingSlot;
    const { count: playersCount, valid, error } = getSelectedPlayersValidation(fac, slot);
    if (!valid) {
      onNotify(error || `Enter 1 to ${fac.capacity} members`, "error");
      return;
    }
    setBusy(true);
    try {
      if (rescheduleTargetId) {
        const res = await graphqlRequest<{
          cancelOrRescheduleFacilityBooking: BookedAmenity;
        }>(
          `mutation($id: UUID!, $newSlotId: UUID!, $guestsCount: Int) {
            cancelOrRescheduleFacilityBooking(facilityBookingId: $id, newSlotId: $newSlotId, guestsCount: $guestsCount) {
              id slotId facilitySlug facilityName slotDate startTime endTime guestsCount status
            }
          }`,
          { id: rescheduleTargetId, newSlotId: slot.id, guestsCount: playersCount },
        );
        const updated = res.cancelOrRescheduleFacilityBooking;
        setMyBookings((prev) => prev.map((b) => (b.id === updated.id ? updated : b)));
        setRescheduleTargetId(null);
        setSelectedBookingSlot(null);
        void Promise.all([loadData(), refreshStay()]);
        onNotify(
          `Rescheduled ${updated.facilityName} to ${updated.startTime.slice(0, 5)} (${updated.guestsCount} members)`,
          "success",
        );
        return;
      }

      const res = await graphqlRequest<{ bookFacilitySlot: BookedAmenity }>(
        `mutation($slotId: UUID!, $guestId: UUID!, $bookingId: UUID, $guestsCount: Int!) {
          bookFacilitySlot(slotId: $slotId, guestId: $guestId, bookingId: $bookingId, guestsCount: $guestsCount) {
            id slotId facilitySlug facilityName slotDate startTime endTime guestsCount status
          }
        }`,
        {
          slotId: slot.id,
          guestId: stay.guest.id,
          bookingId: stay.bookingId,
          guestsCount: playersCount,
        },
      );
      const booked = res.bookFacilitySlot;
      setMyBookings((prev) => [booked, ...prev]);
      setSelectedBookingSlot(null);
      setFacilities((prev) =>
        prev.map((f) => ({
          ...f,
          slots: f.slots.map((s) =>
            s.id === slot.id
              ? {
                  ...s,
                  bookedCount: s.bookedCount + playersCount,
                  availableSpots: Math.max(0, s.availableSpots - playersCount),
                }
              : s,
          ),
        })),
      );
      void Promise.all([loadData(), refreshStay()]);
      onNotify(
        `Booked ${booked.facilityName} (${playersCount} ${playersCount === 1 ? "member" : "members"}) at ${booked.startTime.slice(0, 5)}! Reminder set 15m before.`,
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Booking failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const cancelBooking = async (bookingId: string) => {
    setBusy(true);
    try {
      await graphqlRequest(
        `mutation($id: UUID!) {
          cancelOrRescheduleFacilityBooking(facilityBookingId: $id) { id status }
        }`,
        { id: bookingId },
      );
      setMyBookings((prev) => prev.filter((b) => b.id !== bookingId));
      await Promise.all([loadData(), refreshStay()]);
      onNotify("Amenity booking cancelled, capacity & folio refunded.", "info");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Cancel failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const visibleMenu =
    menuCat === "ALL" ? menu : menu.filter((m) => m.category === menuCat);

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      <SectionHeroCard
        image={section === "DINING" ? KITCHEN_HERO_IMAGE : GAMES_HERO_IMAGE}
        eyebrow="CURATED CULINARY & WELLNESS"
        title={section === "DINING" ? "In-Room Dining & Coastal Kitchen" : "Games, Courts, Pool & Spa"}
        subtitle={
          section === "DINING"
            ? "Chef-prepared breakfast, coastal bowls, and beverages delivered hot to your suite."
            : "Reserve infinity pool sessions, badminton, snooker, table tennis, and spa access."
        }
      />

      {/* Top Section Switcher */}
      <View style={sharedStyles.rowWrap}>
        {(["DINING", "AMENITIES"] as const).map((s) => (
          <Pressable
            key={s}
            onPress={() => setSection(s)}
            style={[
              sharedStyles.badge,
              {
                paddingVertical: 8,
                paddingHorizontal: 14,
                backgroundColor: section === s ? COLORS.navy : COLORS.card,
                borderWidth: 1,
                borderColor: COLORS.border,
              },
            ]}
          >
            <Text style={[sharedStyles.badgeText, { color: section === s ? "#FFF" : COLORS.text }]}>
              {s === "DINING" ? "In-Room Dining" : "Resort Amenities & Pool"}
            </Text>
          </Pressable>
        ))}
      </View>

      {section === "DINING" ? (
        <>
          <View style={sharedStyles.rowWrap}>
            {MENU_CATS.map((cat) => (
              <Pressable
                key={cat}
                onPress={() => setMenuCat(cat)}
                style={[
                  sharedStyles.badge,
                  {
                    backgroundColor: menuCat === cat ? COLORS.teal : COLORS.card,
                    borderWidth: 1,
                    borderColor: COLORS.border,
                  },
                ]}
              >
                <Text
                  style={[
                    sharedStyles.badgeText,
                    { color: menuCat === cat ? "#FFF" : COLORS.text },
                  ]}
                >
                  {cat.replace("_", " ")}
                </Text>
              </Pressable>
            ))}
          </View>

          {cartEntries.length > 0 && (
            <View
              style={[
                sharedStyles.card,
                { backgroundColor: COLORS.tealSoft, borderColor: COLORS.teal },
              ]}
            >
              <View style={sharedStyles.rowBetween}>
                <Text style={sharedStyles.subheading}>
                  Your Order Cart ({cartEntries.reduce((s, e) => s + e.qty, 0)} items)
                </Text>
                <Text style={{ fontWeight: "800", color: COLORS.navy, fontSize: 16 }}>
                  {formatMoney(cartTotalCents)}
                </Text>
              </View>
              {cartEntries.map(({ item, qty }) => (
                <View key={item.id} style={sharedStyles.rowBetween}>
                  <Text style={{ color: COLORS.text }}>
                    {qty}× {item.name}
                  </Text>
                  <Pressable onPress={() => removeFromCart(item.id)}>
                    <Text style={{ color: COLORS.red, fontWeight: "700" }}>− Remove</Text>
                  </Pressable>
                </View>
              ))}
              <Pressable disabled={busy} onPress={() => void placeOrder()} style={sharedStyles.btnTeal}>
                <Text style={sharedStyles.btnTextLight}>
                  {busy ? "Placing Order..." : "Place Order & Charge Folio"}
                </Text>
              </Pressable>
            </View>
          )}

          {visibleMenu.map((item) => (
            <View key={item.id} style={sharedStyles.card}>
              <View style={sharedStyles.rowBetween}>
                <View style={{ flex: 1 }}>
                  <Text style={sharedStyles.subheading}>{item.name}</Text>
                  <Text style={sharedStyles.muted}>{item.description}</Text>
                </View>
                <Text style={{ fontWeight: "800", color: COLORS.navy }}>
                  {formatMoney(item.priceCents)}
                </Text>
              </View>
              <View style={sharedStyles.rowBetween}>
                <View style={sharedStyles.rowWrap}>
                  {item.dietaryTags.map((tag) => (
                    <View key={tag} style={[sharedStyles.badge, { backgroundColor: COLORS.bg }]}>
                      <Text style={{ fontSize: 11, color: COLORS.muted, fontWeight: "600" }}>
                        {tag}
                      </Text>
                    </View>
                  ))}
                </View>
                <Pressable onPress={() => addToCart(item.id)} style={sharedStyles.btnPrimary}>
                  <Text style={sharedStyles.btnTextLight}>
                    + Add {cart[item.id] ? `(${cart[item.id]})` : ""}
                  </Text>
                </Pressable>
              </View>
            </View>
          ))}
        </>
      ) : (
        <>
          {/* Day Toggle */}
          <View style={sharedStyles.rowWrap}>
            {([0, 1] as const).map((offset) => (
              <Pressable
                key={offset}
                onPress={() => setDayOffset(offset)}
                style={[
                  sharedStyles.badge,
                  {
                    paddingVertical: 7,
                    paddingHorizontal: 14,
                    backgroundColor: dayOffset === offset ? COLORS.teal : COLORS.card,
                    borderWidth: 1,
                    borderColor: COLORS.border,
                  },
                ]}
              >
                <Text
                  style={[
                    sharedStyles.badgeText,
                    { color: dayOffset === offset ? "#FFF" : COLORS.text },
                  ]}
                >
                  {offset === 0 ? `Today (${localIsoDate(0)})` : `Tomorrow (${localIsoDate(1)})`}
                </Text>
              </Pressable>
            ))}
          </View>

          {rescheduleTargetId && (
            <View style={[sharedStyles.card, { backgroundColor: COLORS.amberSoft }]}>
              <View style={sharedStyles.rowBetween}>
                <Text style={{ color: COLORS.amber, fontWeight: "700" }}>
                  Tap any open slot below to reschedule your booking
                </Text>
                <Pressable onPress={() => setRescheduleTargetId(null)}>
                  <Text style={{ color: COLORS.navy, fontWeight: "700" }}>Cancel</Text>
                </Pressable>
              </View>
            </View>
          )}

          {myBookings.length > 0 && (
            <View style={sharedStyles.card}>
              <Text style={sharedStyles.subheading}>My Amenity Reservations</Text>
              {myBookings.map((b) => {
                const currentMem = b.guestsCount || 1;
                return (
                <View key={b.id} style={sharedStyles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                      {b.facilityName}
                    </Text>
                    <Text style={sharedStyles.muted}>
                      {b.slotDate} • {b.startTime.slice(0, 5)}–{b.endTime.slice(0, 5)} •{" "}
                      {currentMem} {currentMem === 1 ? "member (1 spot)" : `members (${currentMem} spots)`}
                    </Text>
                  </View>
                  <View style={sharedStyles.rowWrap}>
                    <Pressable
                      onPress={() => setRescheduleTargetId(b.id)}
                      style={sharedStyles.btnOutline}
                    >
                      <Text style={sharedStyles.btnTextDark}>Reschedule</Text>
                    </Pressable>
                    <Pressable
                      onPress={() => void cancelBooking(b.id)}
                      style={sharedStyles.btnDanger}
                    >
                      <Text style={sharedStyles.btnTextLight}>Cancel</Text>
                    </Pressable>
                  </View>
                </View>
                );
              })}
            </View>
          )}

          {facilities.map((fac) => {
            const isBusy = fac.liveStatus === "Busy";
            const activeSelection =
              selectedBookingSlot?.fac.id === fac.id ? selectedBookingSlot : null;
            const validation = activeSelection
              ? getSelectedPlayersValidation(fac, activeSelection.slot)
              : null;
            return (
              <View key={fac.id} style={sharedStyles.card}>
                <View style={sharedStyles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={sharedStyles.heading}>{fac.name}</Text>
                    <Text style={sharedStyles.muted}>
                      {fac.category} • Max {fac.capacity} members •{" "}
                      {fac.priceCents > 0 ? formatMoney(fac.priceCents) : "Complimentary"}
                    </Text>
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

                <View style={sharedStyles.rowWrap}>
                  {fac.slots.map((slot) => {
                    const full = slot.availableSpots <= 0;
                    const isSelected = activeSelection?.slot.id === slot.id;
                    return (
                      <Pressable
                        key={slot.id}
                        disabled={busy || full}
                        onPress={() => selectSlotForPartySize(fac, slot)}
                        style={{
                          paddingHorizontal: 10,
                          paddingVertical: 8,
                          borderRadius: 10,
                          borderWidth: 1,
                          borderColor: isSelected
                            ? COLORS.navy
                            : full
                              ? COLORS.border
                              : COLORS.teal,
                          backgroundColor: isSelected
                            ? COLORS.navy
                            : full
                              ? COLORS.bg
                              : COLORS.card,
                          opacity: full ? 0.55 : 1,
                        }}
                      >
                        <Text
                          style={{
                            fontWeight: "700",
                            fontSize: 12,
                            color: isSelected ? "#FFFFFF" : COLORS.navy,
                          }}
                        >
                          {slot.startTime.slice(0, 5)}
                        </Text>
                        <Text
                          style={{
                            fontSize: 11,
                            color: isSelected
                              ? "#D1DCE6"
                              : full
                                ? COLORS.red
                                : COLORS.teal,
                          }}
                        >
                          {full
                            ? `Full (${slot.capacity}/${slot.capacity})`
                            : `${slot.availableSpots}/${slot.capacity} left`}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>

                {activeSelection && validation && (
                  <View
                    style={[
                      sharedStyles.softPanel,
                      {
                        borderWidth: 1,
                        borderColor: validation.error ? COLORS.red : COLORS.teal,
                        gap: 10,
                      },
                    ]}
                  >
                    <View style={sharedStyles.rowBetween}>
                      <View style={{ flex: 1 }}>
                        <Text style={{ fontSize: 12, fontWeight: "700", color: COLORS.navy }}>
                          Slot {activeSelection.slot.startTime.slice(0, 5)}–
                          {activeSelection.slot.endTime.slice(0, 5)} • How many members? (Max{" "}
                          {validation.maxAllowed})
                        </Text>
                        {validation.error ? (
                          <Text style={{ fontSize: 11, color: COLORS.red, fontWeight: "600" }}>
                            {validation.error}
                          </Text>
                        ) : (
                          <Text style={{ fontSize: 11, color: COLORS.muted }}>
                            Uses {validation.count}{" "}
                            {validation.count === 1 ? "spot" : "spots"} out of{" "}
                            {activeSelection.slot.availableSpots} left
                          </Text>
                        )}
                      </View>
                      <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                        <Pressable
                          disabled={busy || (parseInt(playersInput || "1", 10) || 1) <= 1}
                          onPress={() => {
                            const cur = parseInt(playersInput.trim(), 10);
                            const next = Number.isNaN(cur) ? 1 : Math.max(1, cur - 1);
                            setPlayersInput(String(next));
                          }}
                          style={[
                            sharedStyles.btnOutline,
                            {
                              paddingHorizontal: 12,
                              paddingVertical: 7,
                              opacity: (parseInt(playersInput || "1", 10) || 1) <= 1 ? 0.45 : 1,
                            },
                          ]}
                        >
                          <Text style={sharedStyles.btnTextDark}>−</Text>
                        </Pressable>
                        <TextInput
                          value={playersInput}
                          onChangeText={(txt) => setPlayersInput(txt.replace(/[^0-9]/g, ""))}
                          keyboardType="number-pad"
                          maxLength={2}
                          placeholder="1"
                          style={[
                            sharedStyles.input,
                            {
                              width: 56,
                              textAlign: "center",
                              fontWeight: "700",
                              paddingVertical: 7,
                              backgroundColor: COLORS.card,
                              borderColor: validation.error ? COLORS.red : COLORS.border,
                            },
                          ]}
                        />
                        <Pressable
                          disabled={
                            busy ||
                            (parseInt(playersInput || "1", 10) || 1) >= validation.maxAllowed
                          }
                          onPress={() => {
                            const cur = parseInt(playersInput.trim(), 10);
                            const next = Number.isNaN(cur)
                              ? 1
                              : Math.min(validation.maxAllowed, Math.max(1, cur + 1));
                            setPlayersInput(String(next));
                          }}
                          style={[
                            sharedStyles.btnOutline,
                            {
                              paddingHorizontal: 12,
                              paddingVertical: 7,
                              opacity:
                                (parseInt(playersInput || "1", 10) || 1) >= validation.maxAllowed
                                  ? 0.45
                                  : 1,
                            },
                          ]}
                        >
                          <Text style={sharedStyles.btnTextDark}>+</Text>
                        </Pressable>
                      </View>
                    </View>
                    <View style={sharedStyles.rowWrap}>
                      <Pressable
                        onPress={() => setSelectedBookingSlot(null)}
                        style={sharedStyles.btnOutline}
                      >
                        <Text style={sharedStyles.btnTextDark}>Cancel</Text>
                      </Pressable>
                      <Pressable
                        disabled={busy || !validation.valid}
                        onPress={() => void confirmSelectedSlotBooking()}
                        style={[
                          sharedStyles.btnTeal,
                          { flex: 1, opacity: busy || !validation.valid ? 0.5 : 1 },
                        ]}
                      >
                        <Text style={sharedStyles.btnTextLight}>
                          {rescheduleTargetId
                            ? `Confirm Reschedule (${validation.count})`
                            : `Confirm Reservation (${validation.count})`}
                        </Text>
                      </Pressable>
                    </View>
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

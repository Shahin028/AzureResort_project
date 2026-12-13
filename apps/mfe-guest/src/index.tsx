import React, { useState } from "react";
import {
  ActivityIndicator,
  Image,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import * as DocumentPicker from "expo-document-picker";
import { Ionicons } from "@expo/vector-icons";
import { COLORS, SERIF_FONT, formatMoney, sharedStyles } from "../../shared/theme";
import { stayOptionForRoomType } from "../../shared/staysCatalog";
import { MfeProps } from "../../shared/types";

const DOC_TYPES = ["PASSPORT", "DRIVERS_LICENSE", "NATIONAL_ID"];
const PAY_METHODS = ["CARD", "UPI", "APPLE_PAY"];

interface CheckoutMfeProps extends MfeProps {
  onBookAnotherStay?: () => void;
}

function useBillingAndCheckout({
  apiBaseUrl,
  accessToken,
  graphqlRequest,
  stay,
  refreshStay,
  onNotify,
}: Pick<
  MfeProps,
  "apiBaseUrl" | "accessToken" | "graphqlRequest" | "stay" | "refreshStay" | "onNotify"
>) {
  const [payMethod, setPayMethod] = useState("CARD");
  const [busy, setBusy] = useState(false);

  const handlePayBalance = async () => {
    if (!stay || stay.balanceDueCents <= 0) return;
    setBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/billing/${stay.bookingId}/pay`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({ amount_cents: stay.balanceDueCents, method: payMethod }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Payment failed");
      await refreshStay();
      onNotify(
        `All bills paid (${data.receipt_ref})! Now tap "Checkout Now & Finalize Stay" below to complete departure.`,
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Payment failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const handleCheckout = async () => {
    if (!stay) return;
    if (stay.balanceDueCents > 0) {
      onNotify("Please pay all outstanding bills before checking out.", "error");
      return;
    }
    setBusy(true);
    try {
      const res = await graphqlRequest<{
        checkoutGuest: {
          roomNumber: string;
          folioTotalCents: number;
          roomStatus: string;
        };
      }>(
        `mutation($bookingId: UUID!) {
          checkoutGuest(bookingId: $bookingId) {
            bookingId
            roomNumber
            roomStatus
            folioTotalCents
          }
        }`,
        { bookingId: stay.bookingId },
      );
      await refreshStay();
      onNotify(
        `Checked out Room ${res.checkoutGuest.roomNumber}. Settled ${formatMoney(res.checkoutGuest.folioTotalCents)}.`,
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Checkout failed", "error");
    } finally {
      setBusy(false);
    }
  };

  return { payMethod, setPayMethod, busy, setBusy, handlePayBalance, handleCheckout };
}

export function GuestStayMfe({
  apiBaseUrl,
  accessToken,
  stay,
  refreshStay,
  onNotify,
}: MfeProps) {
  const [docType, setDocType] = useState("PASSPORT");
  const [busy, setBusy] = useState(false);
  const [unlockStatus, setUnlockStatus] = useState<string | null>(null);

  if (!stay) {
    return (
      <View style={[sharedStyles.screen, styles.center]}>
        <ActivityIndicator size="large" color={COLORS.navy} />
        <Text style={sharedStyles.muted}>Loading stay details...</Text>
      </View>
    );
  }

  const uploadIdBytes = async (
    filePart: Blob | { uri: string; name: string; type: string },
    filename: string,
  ) => {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("document_type", docType);
      if (filePart instanceof Blob) {
        form.append("file", filePart, filename);
      } else {
        form.append("file", filePart as unknown as Blob);
      }
      const res = await fetch(
        `${apiBaseUrl}/api/checkin/${stay.bookingId}/upload-id`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          body: form,
        },
      );
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "ID upload failed");
      }
      await refreshStay();
      onNotify(
        data.digital_key?.issued
          ? "ID encrypted & verified! Digital Room Key issued."
          : "ID encrypted & verified! Waiting for room to be marked CLEAN.",
        "success",
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Upload failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const handlePickAndUploadId = async () => {
    try {
      const picked = await DocumentPicker.getDocumentAsync({
        type: ["image/*", "application/pdf"],
        copyToCacheDirectory: true,
      });
      if (picked.canceled || !picked.assets?.length) {
        return;
      }
      const asset = picked.assets[0];
      if (Platform.OS === "web" && asset.file) {
        await uploadIdBytes(asset.file, asset.name || "guest-id.png");
      } else {
        await uploadIdBytes(
          {
            uri: asset.uri,
            name: asset.name || "guest-id.jpg",
            type: asset.mimeType || "image/jpeg",
          },
          asset.name || "guest-id.jpg",
        );
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "File picker error", "error");
    }
  };

  const handleVerifyDoorTap = async () => {
    if (!stay.digitalKeyToken) return;
    setBusy(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/keys/verify`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({ token: stay.digitalKeyToken }),
      });
      const data = await res.json();
      if (data.valid) {
        setUnlockStatus(`Unlocked Room ${data.claims?.room_number} ✓ — Welcome!`);
        onNotify(`Smart lock unlocked Room ${stay.room.roomNumber}!`, "success");
        void refreshStay();
      } else {
        setUnlockStatus(data.error || "Key rejected");
        onNotify(data.error || "Key rejected", "error");
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Door verify failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const isIdVerified = stay.guest.idVerificationStatus === "ID_VERIFIED";
  const isRoomOccupied = stay.room.status === "OCCUPIED";
  const isRoomClean = stay.room.status === "CLEAN" || isRoomOccupied;
  const isRoomPreCheck = stay.room.status === "PRE_CHECK" || stay.room.status === "LIGHT_CLEANING";
  const isRoomCleaning = stay.room.status === "CLEANING" || isRoomPreCheck;
  const suiteInfo = stayOptionForRoomType(stay.room.roomType);

  const statusTone = isRoomClean
    ? { bg: COLORS.greenSoft, fg: COLORS.green }
    : isRoomPreCheck
      ? { bg: "#F3EEFF", fg: "#6D28D9" }
      : isRoomCleaning
        ? { bg: COLORS.tealSoft, fg: COLORS.teal }
        : { bg: COLORS.amberSoft, fg: COLORS.amber };

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      {/* Live Room Readiness Editorial Card */}
      <View style={[sharedStyles.card, { padding: 0, overflow: "hidden" }]}>
        <View style={{ position: "relative", height: 156, width: "100%" }}>
          <Image source={suiteInfo.image} style={{ width: "100%", height: "100%" }} resizeMode="cover" />
          <View style={styles.heroImgTopRow}>
            <View style={styles.heroGlassPill}>
              <Text style={{ fontSize: 11, fontWeight: "700", color: COLORS.navy }}>
                {stay.bookingRef} • {stay.guest.loyaltyTier}
              </Text>
            </View>
            <View style={[sharedStyles.badge, { backgroundColor: statusTone.bg }]}>
              <Text style={[sharedStyles.badgeText, { color: statusTone.fg }]}>
                Room {stay.room.roomNumber}:{" "}
                {isRoomOccupied
                  ? "OCCUPIED"
                  : isRoomClean
                    ? "CLEANED"
                    : isRoomPreCheck
                      ? "PRE-CHECK"
                      : stay.room.status === "DIRTY"
                        ? "PREPARING"
                        : stay.room.status}
              </Text>
            </View>
          </View>
        </View>

        <View style={{ padding: 18, gap: 12 }}>
          <View style={sharedStyles.rowBetween}>
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={sharedStyles.eyebrow}>
                {stay.room.roomType} • FLOOR {stay.room.floor} • {stay.status}
              </Text>
              <Text style={sharedStyles.heading}>{suiteInfo.title}</Text>
              <Text style={sharedStyles.muted}>Welcome, {stay.guest.fullName}</Text>
            </View>
          </View>

          <View style={styles.progressRow}>
            {(["DIRTY", "CLEANING", "CLEAN"] as const).map((step) => {
              const label =
                step === "DIRTY"
                  ? "SCHEDULED"
                  : step === "CLEANING"
                    ? isRoomPreCheck
                      ? "PRE-CHECK"
                      : "CLEANING"
                    : isRoomOccupied
                      ? "OCCUPIED"
                      : "CLEANED";
              const active =
                stay.room.status === step ||
                (step === "DIRTY" && (isRoomCleaning || isRoomClean)) ||
                (step === "CLEANING" && (isRoomPreCheck || isRoomClean)) ||
                (step === "CLEAN" && isRoomOccupied);
              return (
                <View
                  key={step}
                  style={[
                    styles.progressStep,
                    {
                      backgroundColor: active ? COLORS.navy : COLORS.surfaceSoft,
                      borderColor: active ? COLORS.navy : COLORS.border,
                    },
                  ]}
                >
                  <Text
                    style={{
                      fontSize: 11,
                      fontWeight: "700",
                      letterSpacing: 0.6,
                      color: active ? "#FFF" : COLORS.muted,
                    }}
                  >
                    {label}
                  </Text>
                </View>
              );
            })}
          </View>
        </View>
      </View>

      {/* Step 1: Mobile Check-In & Encrypted ID Upload */}
      <View style={sharedStyles.card}>
        <View style={sharedStyles.rowBetween}>
          <View>
            <Text style={sharedStyles.eyebrow}>STEP 1 • CHECK-IN</Text>
            <Text style={sharedStyles.subheading}>Identity Verification (Fernet Encrypted)</Text>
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
              {stay.guest.idVerificationStatus}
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
              <Text
                style={[
                  sharedStyles.badgeText,
                  { color: docType === dt ? "#FFF" : COLORS.navy },
                ]}
              >
                {dt.replace("_", " ")}
              </Text>
            </Pressable>
          ))}
        </View>

        <Pressable
          disabled={busy}
          onPress={handlePickAndUploadId}
          style={[sharedStyles.btnPrimary, styles.btnIconRow]}
        >
          <Ionicons name="shield-checkmark-outline" size={16} color="#FFFFFF" />
          <Text style={sharedStyles.btnTextLight}>
            {isIdVerified ? "Re-Upload Government ID" : "Upload Government ID Photo / PDF"}
          </Text>
        </Pressable>
      </View>

      {/* Step 2: Live Digital Room Key */}
      <View
        style={[
          sharedStyles.card,
          stay.digitalKeyToken
            ? { backgroundColor: COLORS.navy, borderColor: COLORS.navy }
            : { borderColor: statusTone.fg },
        ]}
      >
        <View style={sharedStyles.rowBetween}>
          <Text style={[sharedStyles.eyebrow, stay.digitalKeyToken ? { color: "#C5D5E4" } : null]}>
            STEP 2 • DIGITAL KEY PASS
          </Text>
          {stay.digitalKeyToken && (
            <View style={[sharedStyles.badge, { backgroundColor: "rgba(255,255,255,0.16)" }]}>
              <Text style={[sharedStyles.badgeText, { color: "#FFFFFF" }]}>ACTIVE</Text>
            </View>
          )}
        </View>

        {stay.digitalKeyToken ? (
          <>
            <Text style={{ fontFamily: SERIF_FONT, fontSize: 24, fontWeight: "600", color: "#FFFFFF" }}>
              Room {stay.room.roomNumber} Digital Key
            </Text>
            <Text style={{ fontSize: 12, color: "#D1DCE6" }}>
              Signed JWT expires:{" "}
              {stay.digitalKeyExpiresAt
                ? new Date(stay.digitalKeyExpiresAt).toLocaleString()
                : "24h"}
            </Text>
            <Text style={styles.tokenPreviewDark} numberOfLines={2}>
              {stay.digitalKeyToken}
            </Text>
            <Pressable
              disabled={busy}
              onPress={handleVerifyDoorTap}
              style={[sharedStyles.btnTeal, styles.btnIconRow]}
            >
              <Ionicons name="key-outline" size={16} color="#FFFFFF" />
              <Text style={sharedStyles.btnTextLight}>
                {unlockStatus || "Tap to Unlock Door (Verify JWT)"}
              </Text>
            </Pressable>
          </>
        ) : (
          <View style={{ gap: 6 }}>
            <Text style={{ fontFamily: SERIF_FONT, fontSize: 18, fontWeight: "600", color: statusTone.fg }}>
              {isRoomClean && !isIdVerified
                ? "Room is CLEANED — verify your Government ID above to unlock"
                : isRoomPreCheck
                  ? `Staff are completing a pre-arrival check & refresh on Room ${stay.room.roomNumber}...`
                  : isRoomCleaning
                    ? `Staff are cleaning & checking Room ${stay.room.roomNumber}...`
                    : `Cleaning instruction sent for Room ${stay.room.roomNumber}`}
            </Text>
            <Text style={sharedStyles.muted}>
              Staff inspect and click Cleaned on Room {stay.room.roomNumber}. From that moment onwards, your private Digital Room Key activates live here so you can unlock the room.
            </Text>
          </View>
        )}
      </View>
    </ScrollView>
  );
}

export function CheckoutMfe({
  apiBaseUrl,
  accessToken,
  graphqlRequest,
  stay,
  refreshStay,
  onNotify,
  onBookAnotherStay,
}: CheckoutMfeProps) {
  const { payMethod, setPayMethod, busy, handlePayBalance, handleCheckout } =
    useBillingAndCheckout({
      apiBaseUrl,
      accessToken,
      graphqlRequest,
      stay,
      refreshStay,
      onNotify,
    });

  if (!stay) {
    return (
      <View style={[sharedStyles.screen, styles.center]}>
        <ActivityIndicator size="large" color={COLORS.navy} />
        <Text style={sharedStyles.muted}>Loading billing & checkout...</Text>
      </View>
    );
  }

  const suiteInfo = stayOptionForRoomType(stay.room.roomType);
  const allBillsPaid = stay.balanceDueCents === 0;

  return (
    <ScrollView style={sharedStyles.screen} contentContainerStyle={sharedStyles.content}>
      <View style={{ gap: 4 }}>
        <Text style={sharedStyles.eyebrow}>BILL SETTLEMENT & EXPRESS DEPARTURE</Text>
        <Text style={sharedStyles.serifDisplay}>Checkout</Text>
      </View>

      {/* Stay Overview */}
      <View style={sharedStyles.card}>
        <View style={{ flexDirection: "row", gap: 12, alignItems: "center" }}>
          <Image
            source={suiteInfo.image}
            style={{ width: 68, height: 68, borderRadius: 12 }}
            resizeMode="cover"
          />
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={sharedStyles.heading}>{suiteInfo.title}</Text>
            <Text style={sharedStyles.eyebrow}>
              ROOM {stay.room.roomNumber} • {stay.bookingRef}
            </Text>
            <Text style={sharedStyles.muted}>
              {stay.guest.fullName} • Checkout target:{" "}
              {new Date(stay.checkOutAt).toLocaleDateString()}
            </Text>
          </View>
          <View
            style={[
              sharedStyles.badge,
              { backgroundColor: stay.checkedOut ? COLORS.greenSoft : COLORS.tealSoft },
            ]}
          >
            <Text
              style={[
                sharedStyles.badgeText,
                { color: stay.checkedOut ? COLORS.green : COLORS.teal },
              ]}
            >
              {stay.checkedOut ? "CHECKED OUT ✓" : "ACTIVE STAY"}
            </Text>
          </View>
        </View>
      </View>

      {/* Itemized Bill Breakdown */}
      <View style={sharedStyles.card}>
        <View style={sharedStyles.rowBetween}>
          <View>
            <Text style={sharedStyles.eyebrow}>ITEMIZED BILLS</Text>
            <Text style={sharedStyles.heading}>Stay Folio Breakdown</Text>
          </View>
          <View
            style={[
              sharedStyles.badge,
              { backgroundColor: allBillsPaid ? COLORS.greenSoft : COLORS.amberSoft },
            ]}
          >
            <Text
              style={[
                sharedStyles.badgeText,
                { color: allBillsPaid ? COLORS.green : COLORS.amber },
              ]}
            >
              {allBillsPaid ? "SETTLED ✓" : `DUE: ${formatMoney(stay.balanceDueCents)}`}
            </Text>
          </View>
        </View>

        <View style={sharedStyles.softPanel}>
          {stay.folioItems.map((line) => (
            <View key={line.id} style={sharedStyles.rowBetween}>
              <View style={{ flex: 1 }}>
                <Text style={{ fontSize: 13, fontWeight: "600", color: COLORS.text }}>
                  {line.description}
                </Text>
                <Text style={sharedStyles.eyebrow}>
                  {line.category} • {new Date(line.createdAt).toLocaleDateString()}
                </Text>
              </View>
              <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                {formatMoney(line.amountCents)}
              </Text>
            </View>
          ))}

          <View style={{ borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: 10, marginTop: 4, gap: 6 }}>
            <View style={sharedStyles.rowBetween}>
              <Text style={sharedStyles.muted}>Total Charges</Text>
              <Text style={{ fontWeight: "700", color: COLORS.navy }}>
                {formatMoney(stay.folioTotalCents)}
              </Text>
            </View>
            <View style={sharedStyles.rowBetween}>
              <Text style={sharedStyles.muted}>Paid So Far</Text>
              <Text style={{ fontWeight: "700", color: COLORS.green }}>
                −{formatMoney(stay.paidCents)}
              </Text>
            </View>
            <View style={sharedStyles.rowBetween}>
              <Text style={sharedStyles.subheading}>Outstanding Balance</Text>
              <Text style={{ fontFamily: SERIF_FONT, fontSize: 22, fontWeight: "700", color: COLORS.navy }}>
                {formatMoney(stay.balanceDueCents)}
              </Text>
            </View>
          </View>
        </View>

        {stay.payments.length > 0 && (
          <View style={{ gap: 4 }}>
            <Text style={sharedStyles.eyebrow}>PAYMENT RECEIPTS</Text>
            {stay.payments.map((p) => (
              <Text key={p.id} style={{ fontSize: 12, color: COLORS.green, fontWeight: "600" }}>
                ✓ {p.receiptRef} • {p.method} • {formatMoney(p.amountCents)}
              </Text>
            ))}
          </View>
        )}
      </View>

      {/* Step 1: Pay All Bills Before Checkout */}
      {!stay.checkedOut && !allBillsPaid && (
        <View style={[sharedStyles.card, { borderColor: COLORS.amber }]}>
          <Text style={sharedStyles.eyebrow}>STEP 1 • SETTLE ALL BILLS</Text>
          <Text style={sharedStyles.subheading}>Pay Remaining Balance Before Checkout</Text>
          <Text style={sharedStyles.muted}>
            Checkout becomes available as soon as your outstanding balance reaches $0.00.
          </Text>
          <View style={sharedStyles.rowWrap}>
            {PAY_METHODS.map((pm) => (
              <Pressable
                key={pm}
                onPress={() => setPayMethod(pm)}
                style={[
                  sharedStyles.badge,
                  {
                    backgroundColor: payMethod === pm ? COLORS.navy : COLORS.surfaceSoft,
                    borderWidth: 1,
                    borderColor: payMethod === pm ? COLORS.navy : COLORS.border,
                  },
                ]}
              >
                <Text style={[sharedStyles.badgeText, { color: payMethod === pm ? "#FFF" : COLORS.navy }]}>
                  {pm.replace("_", " ")}
                </Text>
              </Pressable>
            ))}
          </View>
          <Pressable
            disabled={busy}
            onPress={() => void handlePayBalance()}
            style={[sharedStyles.btnTeal, styles.btnIconRow]}
          >
            {busy ? (
              <ActivityIndicator size="small" color="#FFFFFF" />
            ) : (
              <Ionicons name="card-outline" size={16} color="#FFFFFF" />
            )}
            <Text style={sharedStyles.btnTextLight}>
              {busy ? "Processing Payment..." : `Pay All Bills (${formatMoney(stay.balanceDueCents)})`}
            </Text>
          </Pressable>
        </View>
      )}

      {/* Step 2: Checkout Anytime Once All Bills Are Paid */}
      {!stay.checkedOut ? (
        <View
          style={[
            sharedStyles.card,
            allBillsPaid ? { borderColor: COLORS.green, borderWidth: 1.5 } : null,
          ]}
        >
          <Text style={sharedStyles.eyebrow}>STEP 2 OF 2 • EXPRESS CHECKOUT</Text>
          <Text style={sharedStyles.subheading}>
            {allBillsPaid ? "All Bills Paid — Ready to Checkout" : "Checkout Locked Until Bills Paid"}
          </Text>
          <Text style={sharedStyles.muted}>
            {allBillsPaid
              ? `Checkout whenever you are ready. Room ${stay.room.roomNumber} will be released, your digital key deactivated, and your final invoice synced to the front desk.`
              : `Please settle ${formatMoney(stay.balanceDueCents)} above to unlock checkout.`}
          </Text>
          <Pressable
            disabled={busy || !allBillsPaid}
            onPress={() => void handleCheckout()}
            style={[
              allBillsPaid ? sharedStyles.btnPrimary : sharedStyles.btnOutline,
              styles.btnIconRow,
              { opacity: !busy && allBillsPaid ? 1 : 0.5 },
            ]}
          >
            {busy ? (
              <ActivityIndicator size="small" color="#FFFFFF" />
            ) : (
              <Ionicons
                name={allBillsPaid ? "checkmark-done-outline" : "lock-closed-outline"}
                size={16}
                color={allBillsPaid ? "#FFFFFF" : COLORS.navy}
              />
            )}
            <Text style={allBillsPaid ? sharedStyles.btnTextLight : sharedStyles.btnTextDark}>
              {busy
                ? "Finalizing Checkout..."
                : allBillsPaid
                  ? "Checkout Now & Finalize Stay"
                  : `Pay ${formatMoney(stay.balanceDueCents)} Above to Checkout`}
            </Text>
          </Pressable>
        </View>
      ) : (
        <View style={[sharedStyles.card, { backgroundColor: COLORS.greenSoft, borderColor: COLORS.green }]}>
          <Text style={sharedStyles.eyebrow}>DEPARTURE COMPLETE</Text>
          <Text style={sharedStyles.heading}>Thank You for Staying at Azure & Oak</Text>
          <Text style={{ color: COLORS.green, fontWeight: "600", fontSize: 13 }}>
            ✓ Room {stay.room.roomNumber} checked out • Digital key revoked • Folio synced ({formatMoney(stay.folioTotalCents)} paid)
          </Text>
          {onBookAnotherStay && (
            <Pressable
              onPress={onBookAnotherStay}
              style={[sharedStyles.btnPrimary, styles.btnIconRow, { marginTop: 4 }]}
            >
              <Text style={sharedStyles.btnTextLight}>Explore & Book Another Stay</Text>
              <Ionicons name="arrow-forward" size={16} color="#FFFFFF" />
            </Pressable>
          )}
        </View>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  center: {
    justifyContent: "center",
    alignItems: "center",
    gap: 10,
  },
  heroImgTopRow: {
    position: "absolute",
    top: 12,
    left: 12,
    right: 12,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  heroGlassPill: {
    backgroundColor: "rgba(255,255,255,0.92)",
    paddingHorizontal: 11,
    paddingVertical: 5,
    borderRadius: 999,
  },
  btnIconRow: {
    flexDirection: "row",
    gap: 8,
    alignItems: "center",
    justifyContent: "center",
  },
  progressRow: {
    flexDirection: "row",
    gap: 6,
  },
  progressStep: {
    flex: 1,
    paddingVertical: 7,
    borderRadius: 999,
    alignItems: "center",
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  tokenPreviewDark: {
    fontFamily: Platform.OS === "ios" ? "Courier" : "monospace",
    fontSize: 11,
    color: "#E2E8F0",
    backgroundColor: "rgba(255,255,255,0.1)",
    padding: 10,
    borderRadius: 10,
  },
});

import React from "react";
import { Image, ImageSourcePropType, Pressable, StyleSheet, Text, View } from "react-native";
import { COLORS, SERIF_FONT } from "./theme";

interface SectionHeroCardProps {
  image: ImageSourcePropType;
  eyebrow: string;
  title: string;
  subtitle: string;
  actionLabel?: string;
  onAction?: () => void;
}

/** Editorial hero banner placing related coastal hospitality photography behind a section header. */
export function SectionHeroCard({
  image,
  eyebrow,
  title,
  subtitle,
  actionLabel,
  onAction,
}: SectionHeroCardProps) {
  return (
    <View style={styles.heroWrap}>
      <Image source={image} style={styles.heroImg} resizeMode="cover" />
      <View style={styles.scrim} />
      <View style={styles.heroContent}>
        <View style={styles.topRow}>
          <Text style={styles.eyebrow}>{eyebrow}</Text>
          {actionLabel && onAction && (
            <Pressable onPress={onAction} style={styles.actionPill}>
              <Text style={styles.actionText}>{actionLabel}</Text>
            </Pressable>
          )}
        </View>
        <View style={styles.bottomBlock}>
          <Text style={styles.title}>{title}</Text>
          <Text style={styles.subtitle}>{subtitle}</Text>
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  heroWrap: {
    position: "relative",
    height: 152,
    borderRadius: 18,
    overflow: "hidden",
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.navy,
  },
  heroImg: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    width: "100%",
    height: "100%",
  },
  scrim: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: "rgba(15, 43, 70, 0.56)",
  },
  heroContent: {
    flex: 1,
    padding: 16,
    justifyContent: "space-between",
  },
  topRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
  },
  eyebrow: {
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 1.4,
    textTransform: "uppercase",
    color: "#E4F2F0",
  },
  actionPill: {
    backgroundColor: "rgba(255, 255, 255, 0.92)",
    paddingHorizontal: 11,
    paddingVertical: 5,
    borderRadius: 999,
  },
  actionText: {
    fontSize: 11,
    fontWeight: "700",
    color: COLORS.navy,
  },
  bottomBlock: {
    gap: 3,
  },
  title: {
    fontFamily: SERIF_FONT,
    fontSize: 22,
    fontWeight: "600",
    color: "#FFFFFF",
  },
  subtitle: {
    fontSize: 12,
    lineHeight: 16,
    color: "#E8EFF5",
  },
});

import type { ImageSourcePropType } from "react-native";

export interface CuratedStayOption {
  id: string;
  roomType: "VILLA" | "SUITE" | "DELUXE" | "STANDARD";
  title: string;
  location: string;
  eyebrow: string;
  tagline: string;
  pricePerNightInr: number;
  maxGuests: number;
  guestsLabel: string;
  bedLabel: string;
  suiteName: string;
  description: string;
  highlights: { icon: string; label: string }[];
  image: ImageSourcePropType;
}

export const HERO_VILLA_IMAGE: ImageSourcePropType = require("./assets/villa-hero.jpg");
export const OCEAN_SUITE_IMAGE: ImageSourcePropType = require("./assets/suite-ocean.jpg");
export const TERRACE_VILLA_IMAGE: ImageSourcePropType = require("./assets/villa-terrace.jpg");
export const KITCHEN_HERO_IMAGE: ImageSourcePropType = require("./assets/kitchen-hero.jpg");
export const GAMES_HERO_IMAGE: ImageSourcePropType = require("./assets/games-hero.jpg");
export const REPAIR_HERO_IMAGE: ImageSourcePropType = require("./assets/repair-hero.jpg");

export const CURATED_STAYS: CuratedStayOption[] = [
  {
    id: "caldera-villa",
    roomType: "VILLA",
    title: "Caldera Ocean Villa",
    location: "CLIFFSIDE SANCTUARY • VILLAS 401–405",
    eyebrow: "PRIVATE POOL / OCEAN VIEWS / UP TO 6 GUESTS",
    tagline: "Coastal Infinity Residence",
    pricePerNightInr: 14000,
    maxGuests: 6,
    guestsLabel: "Up to 6 Guests",
    bedLabel: "2 King Beds + Lounge",
    suiteName: "Caldera Infinity Villa",
    description:
      "Wake up to endless azure horizons. This private sanctuary pairs warm oak timber beams with a heated infinity plunge pool, shaded stone terrace, and instant digital room key access.",
    highlights: [
      { icon: "water-outline", label: "Private Pool" },
      { icon: "people-outline", label: "Up to 6 Guests" },
      { icon: "wifi-outline", label: "Wi-Fi" },
      { icon: "leaf-outline", label: "Spa Access" },
    ],
    image: TERRACE_VILLA_IMAGE,
  },
  {
    id: "seaside-suite",
    roomType: "SUITE",
    title: "Seaside Terrace Suite",
    location: "OCEANFRONT PROMENADE • SUITES 301–305",
    eyebrow: "OCEAN TERRACE / TIMBER CEILING / UP TO 4 GUESTS",
    tagline: "Panoramas & Sunlit Timber",
    pricePerNightInr: 9500,
    maxGuests: 4,
    guestsLabel: "Up to 4 Guests",
    bedLabel: "1 King Bed + Sofa Suite",
    suiteName: "Oceanview Suite",
    description:
      "Floor-to-ceiling sliding glass opens onto a limestone veranda above the bay, blending crisp organic linens, artisan espresso service, and 24-hour mobile concierge.",
    highlights: [
      { icon: "sunny-outline", label: "Sun Terrace" },
      { icon: "people-outline", label: "Up to 4 Guests" },
      { icon: "wifi-outline", label: "Wi-Fi" },
      { icon: "sparkles-outline", label: "Turndown" },
    ],
    image: OCEAN_SUITE_IMAGE,
  },
  {
    id: "oak-deluxe",
    roomType: "DELUXE",
    title: "Azure Veranda Deluxe",
    location: "BAY PAVILION • DELUXE 201–205",
    eyebrow: "VERANDA DAYBED / BAY BREEZE / UP TO 3 GUESTS",
    tagline: "Refined Minimalist Calm",
    pricePerNightInr: 6800,
    maxGuests: 3,
    guestsLabel: "Up to 3 Guests",
    bedLabel: "1 Queen Bed + Daybed",
    suiteName: "Veranda Deluxe Room",
    description:
      "Thoughtfully crafted with brushed oak finishes, sheer linen drapery, direct infinity-pool deck access, and priority housekeeping readiness synced live to your phone.",
    highlights: [
      { icon: "water-outline", label: "Pool Deck" },
      { icon: "people-outline", label: "Up to 3 Guests" },
      { icon: "wifi-outline", label: "Wi-Fi" },
      { icon: "restaurant-outline", label: "In-Room Dining" },
    ],
    image: HERO_VILLA_IMAGE,
  },
  {
    id: "garden-standard",
    roomType: "STANDARD",
    title: "Olive Courtyard Studio",
    location: "BOTANICAL COURTYARD • ROOMS 101–105",
    eyebrow: "QUIET COURTYARD / OAK INTERIORS / UP TO 2 GUESTS",
    tagline: "Serene Courtyard Retreat",
    pricePerNightInr: 4500,
    maxGuests: 2,
    guestsLabel: "Up to 2 Guests",
    bedLabel: "1 Queen Bed",
    suiteName: "Courtyard Studio",
    description:
      "A peaceful coastal hideaway nestled beside ancient olive trees with smart climate control, high-speed fiber, and full access to the tennis courts, gym, and game lounge.",
    highlights: [
      { icon: "leaf-outline", label: "Courtyard" },
      { icon: "people-outline", label: "Up to 2 Guests" },
      { icon: "wifi-outline", label: "Wi-Fi" },
      { icon: "tennisball-outline", label: "Court Access" },
    ],
    image: OCEAN_SUITE_IMAGE,
  },
];

export function stayOptionForRoomType(roomType?: string | null): CuratedStayOption {
  const upper = (roomType || "").toUpperCase();
  return CURATED_STAYS.find((s) => s.roomType === upper) ?? CURATED_STAYS[2];
}

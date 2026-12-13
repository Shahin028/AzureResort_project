export interface FolioLine {
  id: string;
  description: string;
  category: string;
  amountCents: number;
  pmsSynced: boolean;
  createdAt: string;
}

export interface PaymentLine {
  id: string;
  amountCents: number;
  method: string;
  status: string;
  receiptRef: string;
  createdAt: string;
}

export interface StayData {
  bookingId: string;
  bookingRef: string;
  status: string;
  checkedIn: boolean;
  checkedOut: boolean;
  etaAt: string;
  checkOutAt: string;
  guest: {
    id: string;
    fullName: string;
    email: string;
    phone?: string | null;
    idVerificationStatus: string;
    loyaltyTier: string;
  };
  room: {
    id: string;
    roomNumber: string;
    floor: number;
    roomType: string;
    status: string;
    updatedAt: string;
  };
  digitalKeyToken?: string | null;
  digitalKeyExpiresAt?: string | null;
  folioTotalCents: number;
  paidCents: number;
  balanceDueCents: number;
  folioItems: FolioLine[];
  payments: PaymentLine[];
}

export interface WsEvent {
  type: string;
  channel?: string;
  [key: string]: unknown;
}

export type GraphqlRequestFn = <T = Record<string, unknown>>(
  query: string,
  variables?: Record<string, unknown>,
) => Promise<T>;

export interface MfeProps {
  apiBaseUrl: string;
  accessToken: string;
  graphqlRequest: GraphqlRequestFn;
  bookingRef: string;
  stay: StayData | null;
  refreshStay: () => Promise<void>;
  lastWsEvent: WsEvent | null;
  isStaffMode: boolean;
  onNotify: (msg: string, tone?: "info" | "success" | "error") => void;
}

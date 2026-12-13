import { Platform } from "react-native";

export function getApiBaseUrl(): string {
  const fromEnv = process.env.EXPO_PUBLIC_BFF_URL;
  if (fromEnv) return fromEnv.replace(/\/$/, "");

  if (Platform.OS === "web" && typeof window !== "undefined") {
    const host = window.location.hostname || "localhost";
    return `http://${host}:8000`;
  }
  if (Platform.OS === "android") {
    return "http://10.0.2.2:8000";
  }
  return "http://localhost:8000";
}

export function getWsUrl(apiBaseUrl: string, channel: string, accessToken?: string): string {
  const wsBase = apiBaseUrl.replace(/^http/i, "ws");
  const qs = accessToken ? `?token=${encodeURIComponent(accessToken)}` : "";
  return `${wsBase}/ws/${encodeURIComponent(channel)}${qs}`;
}

export async function graphqlRequest<T = Record<string, unknown>>(
  apiBaseUrl: string,
  query: string,
  variables?: Record<string, unknown>,
  accessToken?: string,
): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  const res = await fetch(`${apiBaseUrl}/graphql`, {
    method: "POST",
    headers,
    body: JSON.stringify({ query, variables }),
  });
  const json = await res.json();
  if (json.errors?.length) {
    throw new Error(json.errors[0].message || "GraphQL error");
  }
  return json.data as T;
}

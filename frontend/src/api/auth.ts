import { authHeaders } from "@/api/ask";

const TOKEN_STORAGE_KEY = "trustsql-access-token";

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  password: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

async function parseAuthError(res: Response, fallback: string): Promise<Error> {
  const err = (await res.json().catch(() => ({}))) as { message?: string };
  return new Error(err.message || `${fallback} (${res.status})`);
}

export function storeAccessToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability
  }
}

export async function registerUser(
  payload: RegisterPayload
): Promise<AuthTokenResponse> {
  const res = await fetch("/api/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw await parseAuthError(res, "Registration failed");
  }
  const data = (await res.json()) as AuthTokenResponse;
  storeAccessToken(data.access_token);
  return data;
}

export async function loginUser(
  payload: LoginPayload
): Promise<AuthTokenResponse> {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw await parseAuthError(res, "Login failed");
  }
  const data = (await res.json()) as AuthTokenResponse;
  storeAccessToken(data.access_token);
  return data;
}

export async function fetchCurrentUser(): Promise<AuthUser | null> {
  const res = await fetch("/api/auth/me", {
    headers: authHeaders(),
  });
  if (!res.ok) return null;
  return (await res.json()) as AuthUser;
}

export async function logoutUser(): Promise<void> {
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      headers: authHeaders(),
    });
  } finally {
    storeAccessToken(null);
  }
}

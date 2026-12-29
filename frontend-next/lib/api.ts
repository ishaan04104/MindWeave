const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export type Workspace = {
  id: string;
  name: string;
  role: string;
};

export type Dataset = {
  id: string;
  name: string;
  description?: string | null;
  status: string;
  version: number;
};

export async function api<T>(
  path: string,
  options: RequestInit = {},
  token?: string,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers,
      cache: "no-store",
    });
  } catch {
    throw new Error(
      `Unable to reach the MindWeave API at ${API_URL}. Start it with: make dev`,
    );
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body?.detail);
    throw new ApiError(
      response.status === 401 ? "Your session has expired. Please sign in again."
        : `${detail || "Request failed"} (${response.status}: ${path})`,
      response.status,
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

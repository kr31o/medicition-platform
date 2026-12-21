export class ApiError extends Error {
  constructor(status, code, message, details = {}, requestId = undefined) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

const networkError = () => new ApiError(0, "NETWORK_ERROR", "تعذر الاتصال بالخادم.");

async function loadConfig() {
  const fallback = { currency: "SYP", routing_url: "https://router.project-osrm.org" };
  try {
    const response = await fetch("/config.json", { cache: "no-store" });
    return response.ok ? { ...fallback, ...(await response.json()) } : fallback;
  } catch {
    return fallback;
  }
}

export const CONFIG = await loadConfig();

const ACCESS_KEY = "medplat.access";
export const REFRESH_KEY = "medplat.refresh";

function readToken(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeToken(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
  }
}

function decodePrincipal(token) {
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return { userId: payload.sub, role: payload.role, expiresAt: payload.exp * 1000 };
  } catch {
    return null;
  }
}

function freshAccessToken() {
  const token = readToken(ACCESS_KEY);
  const principal = token ? decodePrincipal(token) : null;
  return principal && principal.expiresAt - Date.now() > 30_000 ? token : null;
}

async function doRefresh() {
  const current = freshAccessToken();
  if (current) return current;
  const token = readToken(REFRESH_KEY);
  if (!token) return null;
  let response;
  try {
    response = await fetch("/api/v1/auth/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: token }),
    });
  } catch {
    throw networkError();
  }
  if (!response.ok) {
    if (response.status === 401 && readToken(REFRESH_KEY) === token) session.clear();
    return null;
  }
  const data = (await response.json()).data;
  session.set(data.access_token, data.refresh_token);
  return data.access_token;
}

let pendingRefresh = null;
function refreshOnce() {
  if (pendingRefresh) return pendingRefresh;
  const refresh = navigator.locks ? navigator.locks.request("medplat-refresh", doRefresh) : doRefresh();
  pendingRefresh = refresh.finally(() => { pendingRefresh = null; });
  return pendingRefresh;
}

export const session = {
  principal() {
    const token = readToken(ACCESS_KEY);
    return token && readToken(REFRESH_KEY) ? decodePrincipal(token) : null;
  },
  set(access, refresh) {
    writeToken(ACCESS_KEY, access);
    writeToken(REFRESH_KEY, refresh);
  },
  clear() {
    writeToken(ACCESS_KEY, null);
    writeToken(REFRESH_KEY, null);
    try {
      sessionStorage.clear();
    } catch {
    }
  },
  async token() {
    return freshAccessToken() ?? (readToken(REFRESH_KEY) ? refreshOnce() : null);
  },
  async check() {
    try {
      return (await session.token()) ? session.principal() : null;
    } catch {
      return session.principal();
    }
  },
  refreshToken: () => readToken(REFRESH_KEY),
};

function buildUrl(path, query) {
  if (!query) return path;
  const params = new URLSearchParams();
  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  });
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

async function send(path, options, retried = false) {
  const headers = { Accept: "application/json", ...options.headers };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.auth !== false) {
    const token = await session.token();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  let response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.form ?? JSON.stringify(options.body),
    });
  } catch {
    throw networkError();
  }
  if (response.status === 401 && options.auth !== false && !retried && readToken(REFRESH_KEY)) {
    writeToken(ACCESS_KEY, null);
    if (await refreshOnce()) return send(path, options, true);
  }
  return response;
}

async function parseResponse(response) {
  if (response.status === 204) return null;
  let body;
  try {
    body = await response.json();
  } catch {
    if (response.ok) throw networkError();
  }
  if (!response.ok) {
    const error = body?.error ?? {};
    throw new ApiError(
      response.status,
      error.code ?? (response.status >= 500 ? "SERVICE_UNAVAILABLE" : "INVALID_REQUEST"),
      error.message ?? response.statusText,
      error.details ?? {},
      body?.request_id,
    );
  }
  return body;
}

export async function api(path, options = {}) {
  const response = await send(path, options);
  const body = await parseResponse(response);
  return body?.data ?? null;
}

export async function apiIfExists(path) {
  try {
    return await api(path);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export async function apiPage(path, query) {
  const response = await send(path, { query });
  const body = await parseResponse(response);
  return { items: body.data, ...body.meta };
}

async function fetchFile(path) {
  const response = await send(path, {});
  if (!response.ok) await parseResponse(response);
  return { blob: await response.blob(), headers: response.headers };
}

export async function apiBlob(path) {
  const { blob, headers } = await fetchFile(path);
  return { blob, type: headers.get("Content-Type") ?? "" };
}

function documentName(disposition) {
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const fallback = /filename="?([^";]+)"?/i.exec(disposition)?.[1] ?? "document";
  if (!encoded) return fallback;
  try {
    return decodeURIComponent(encoded[1]);
  } catch {
    return fallback;
  }
}

export async function apiDownload(path) {
  const { blob, headers } = await fetchFile(path);
  const name = documentName(headers.get("Content-Disposition") ?? "");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function newIdempotencyKey() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID().replace(/-/g, "");
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

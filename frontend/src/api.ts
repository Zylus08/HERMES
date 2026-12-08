import { useCallback, useEffect, useState } from "react";

// The Python schemas own validation and authorization. Views read JSON from those schemas.
export type RecordData = Record<string, any>;
let csrf = "";
export const SESSION_ENDED = "hermes-session-ended";

async function request<T>(path: string, payload?: unknown): Promise<T> {
  const response = await fetch("/api/" + path, payload === undefined ? {
    credentials: "same-origin", cache: "no-store", redirect: "error",
  } : {
    credentials: "same-origin", cache: "no-store", redirect: "error", method: "POST",
    headers: { "Content-Type": "application/json", "X-Hermes-CSRF": csrf },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    if (response.status === 401 && csrf) {
      csrf = "";
      window.dispatchEvent(new Event(SESSION_ENDED));
    }
    const detail = await response.json().catch(() => ({}));
    const invalid = Array.isArray(detail.fields) ? " (" + detail.fields.join(", ") + ")" : "";
    throw new Error((typeof detail.detail === "string" ? detail.detail : "HERMES is unavailable") + invalid);
  }
  return response.json();
}

export async function unlock() {
  const token = new URLSearchParams(location.hash.slice(1)).get("open");
  if (token) history.replaceState(null, "", location.pathname + "#overview");
  const result = token ? await request<{ csrf: string }>("bootstrap", { token }) : await request<{ csrf: string }>("session");
  csrf = result.csrf;
}
export const get = <T = RecordData>(path: string) => request<T>(path);
export const post = <T = RecordData>(path: string, payload: unknown = {}) => request<T>(path, payload);

export async function operate(name: string, payload: unknown, onProgress: (task: RecordData) => void = () => {}): Promise<any> {
  const result = await post("action/" + name, payload);
  if (!result.task) return result.result;
  let task = result.task;
  for (;;) {
    onProgress(task);
    if (task.status === "complete") return task.result;
    if (!["queued", "running"].includes(task.status)) throw new Error(task.error || task.operation);
    await new Promise((resolve) => window.setTimeout(resolve, 550));
    task = await get("task/" + task.id);
  }
}

export function useResource<T = RecordData>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(Boolean(path));
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((old) => old + 1), []);
  useEffect(() => {
    let active = true;
    setData(null);
    setError("");
    setLoading(Boolean(path));
    if (path) get<T>(path).then((result) => {
      if (active) setData(result);
    }).catch((failure) => {
      if (active) setError(failure.message);
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [path, version]);
  return { data, error, loading, refresh };
}

export async function upload(file: File) {
  if (file.size > 8 * 1024 * 1024 || !file.size) throw new Error("Choose a file between 1 byte and 8 MiB.");
  const buffer = new Uint8Array(await file.arrayBuffer());
  const pieces = [];
  for (let offset = 0; offset < buffer.length; offset += 32768) {
    pieces.push(String.fromCharCode(...buffer.slice(offset, offset + 32768)));
  }
  return { filename: file.name, data: btoa(pieces.join("")) };
}

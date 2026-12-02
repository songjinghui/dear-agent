export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const contentType = response.headers.get("Content-Type") || "";
  if (!/^application\/(?:[\w.-]+\+)?json(?:\s*;|$)/i.test(contentType)) {
    throw new Error("接口返回了非 JSON 内容，前后端版本可能不一致。请重启拾光服务后刷新。");
  }
  const body = await response.json().catch(() => {
    throw new Error("接口响应不是有效的 JSON，请重试或检查后台日志。");
  });
  if (!response.ok) throw new Error(body.detail || `请求失败（${response.status}）`);
  return body as T;
}

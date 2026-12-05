import type { Dispatch, FormEvent, SetStateAction } from "react";
import { api } from "./api";
import type { Memory, Session, Settings } from "./types";

type Setter<T> = Dispatch<SetStateAction<T>>;
type Options = {
  settings: Settings; settingsDraft: Settings; apiKey: string;
  setSettings: Setter<Settings>; setSettingsDraft: Setter<Settings>; setApiKey: Setter<string>;
  editingMemory: Memory | "new" | null; memorySearch: string;
  setEditingMemory: Setter<Memory | "new" | null>; refreshMemories: (query: string) => Promise<void>;
  setError: Setter<string>; setNotice: Setter<string>;
};

// Existing settings and manual-memory persistence, extracted from the chat shell.
export function preferenceActions({ settings, settingsDraft, apiKey, setSettings, setSettingsDraft, setApiKey,
  editingMemory, memorySearch, setEditingMemory, refreshMemories, setError, setNotice }: Options) {
  async function saveSettings(event: FormEvent) {
    event.preventDefault(); setError(""); setNotice("");
    try {
      const next = await api<Settings>("/api/settings", {
        method: "PUT", body: JSON.stringify({ ...settingsDraft, api_key: apiKey || null }),
      });
      setSettings(next); setSettingsDraft(next); setApiKey(""); setNotice(next.provider === "codex-app-server" ? "已切换到 Codex Agent" : "设置已保存，API Key 已交由系统凭据存储保管");
      window.setTimeout(() => setNotice(""), 4000);
    } catch (e) { setError((e as Error).message); }
  }
  async function changeDefaultMode(mode: Session["mode"]) {
    try {
      const next = await api<Settings>("/api/settings", {
        method: "PUT", body: JSON.stringify({ ...settings, default_mode: mode, api_key: null }),
      });
      setSettings(next); setSettingsDraft((current) => ({ ...current, default_mode: next.default_mode }));
      setNotice("新对话的默认模式已更新"); window.setTimeout(() => setNotice(""), 2800);
    } catch (e) { setError((e as Error).message); }
  }
  async function removeKey() {
    try { await api("/api/settings/api-key", { method: "DELETE" }); setSettings((s) => ({ ...s, has_api_key: false })); setSettingsDraft((s) => ({ ...s, has_api_key: false })); }
    catch (e) { setError((e as Error).message); }
  }
  async function saveMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const payload = {
      content: String(data.get("content") || "").trim(),
      memory_type: String(data.get("memory_type") || "semantic"),
      importance: Number(data.get("importance") || 3),
      sensitivity: String(data.get("sensitivity") || "normal"),
      topic_id: String(data.get("topic_id") || "uncategorized"),
    };
    try {
      if (editingMemory && editingMemory !== "new") {
        const { topic_id, ...memoryPayload } = payload;
        const factChanged = editingMemory.content !== payload.content
          || editingMemory.memory_type !== payload.memory_type
          || editingMemory.importance !== payload.importance
          || editingMemory.sensitivity !== payload.sensitivity
          || Boolean(editingMemory.expires_at);
        if (factChanged) await api(`/api/memories/${editingMemory.id}`, { method: "PUT", body: JSON.stringify(memoryPayload) });
        if (editingMemory.topic_id !== topic_id) {
          await api(`/api/memories/${editingMemory.id}/topic`, { method: "PUT", body: JSON.stringify({ topic_id }) });
        }
      } else await api("/api/memories", { method: "POST", body: JSON.stringify(payload) });
      setEditingMemory(null); await refreshMemories(memorySearch); setNotice("记忆已保存"); window.setTimeout(() => setNotice(""), 2800);
    } catch (e) { setError((e as Error).message); }
  }
  async function deleteMemory(item: Memory) {
    if (!window.confirm("删除这条记忆？删除后无法恢复。")) return;
    try { await api(`/api/memories/${item.id}`, { method: "DELETE" }); await refreshMemories(memorySearch); }
    catch (e) { setError((e as Error).message); }
  }
  return { saveSettings, changeDefaultMode, removeKey, saveMemory, deleteMemory };
}

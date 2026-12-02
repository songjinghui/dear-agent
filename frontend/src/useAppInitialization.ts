import { useEffect, type Dispatch, type SetStateAction } from "react";
import { api } from "./api";
import type { Session, Settings } from "./types";

export function useAppInitialization(setSessions: Dispatch<SetStateAction<Session[]>>, setSettings: Dispatch<SetStateAction<Settings>>,
  setSettingsDraft: Dispatch<SetStateAction<Settings>>, setSessionId: Dispatch<SetStateAction<string>>, setError: Dispatch<SetStateAction<string>>) {
  useEffect(() => {
    void (async () => {
      try {
        const [items, config] = await Promise.all([
          api<Session[]>("/api/sessions"), api<Settings>("/api/settings"),
        ]);
        setSessions(items);
        setSettings(config);
        setSettingsDraft(config);
        const session = items[0] ?? await api<Session>("/api/sessions", { method: "POST", body: JSON.stringify({ title: "新的对话" }) });
        setSessionId(session.id);
        if (!items.length) setSessions([session]);
      } catch (e) { setError((e as Error).message); }
    })();
  }, [setSessions, setSettings, setSettingsDraft, setSessionId, setError]);
}

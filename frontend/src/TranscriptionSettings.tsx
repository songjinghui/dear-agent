import { FormEvent, useState } from "react";
import { api } from "./api";

export type SpeechConfig = { endpoint: string; model: string; has_api_key: boolean };

export function TranscriptionSettings({ config, onChange, disabled }: { config: SpeechConfig; onChange: (config: SpeechConfig) => void; disabled: boolean }) {
  const [draft, setDraft] = useState(config);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(""); setSaved(false);
    try {
      const next = await api<SpeechConfig>("/api/materials/transcription-settings", { method: "PUT", body: JSON.stringify({ endpoint: draft.endpoint, model: draft.model, api_key: key || null }) });
      onChange(next); setDraft(next); setKey(""); setSaved(true);
    } catch (error) { setError((error as Error).message); }
    finally { setBusy(false); }
  }
  async function removeKey() {
    setBusy(true); setError(""); setSaved(false);
    try { const next = await api<SpeechConfig>("/api/materials/transcription-settings/api-key", { method: "DELETE" }); onChange(next); setDraft(next); }
    catch (error) { setError((error as Error).message); }
    finally { setBusy(false); }
  }
  return <details className="transcription-settings">
    <summary>云端转写设置{config.has_api_key ? " · 已配置" : " · 未配置"}</summary>
    <form onSubmit={(event) => void save(event)}>
      <p>使用兼容音频转写接口的服务。音视频会发送到下面的地址；文字稿和字幕直接读取。</p>
      <label className="field"><span>转写接口完整地址</span><input required type="url" value={draft.endpoint} onChange={(e) => setDraft({ ...draft, endpoint: e.target.value })} placeholder="https://服务地址/v1/audio/transcriptions" disabled={busy || disabled} /></label>
      <label className="field"><span>转写模型</span><input required value={draft.model} onChange={(e) => setDraft({ ...draft, model: e.target.value })} placeholder="服务商提供的语音转写模型名称" disabled={busy || disabled} /></label>
      <label className="field"><span>转写 API Key</span><input type="password" autoComplete="new-password" value={key} onChange={(e) => setKey(e.target.value)} placeholder={config.has_api_key ? "同一接口留空保留；更换地址需重新填写" : "密钥保存在系统凭据管理器"} disabled={busy || disabled} /></label>
      <div className="material-form-actions"><button disabled={busy || disabled} type="submit">保存转写设置</button>{config.has_api_key && <button type="button" disabled={busy || disabled} onClick={() => void removeKey()}>删除转写密钥</button>}</div>
      {error && <p role="alert" className="material-warning">{error}</p>}{saved && <p role="status">转写设置已保存。</p>}
    </form>
  </details>;
}

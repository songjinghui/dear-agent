import { FormEvent, useEffect, useState } from "react";
import { api } from "./api";
import { MaterialCard, type Material } from "./MaterialCard";
import { TranscriptionSettings, type SpeechConfig } from "./TranscriptionSettings";
import "./ExternalMaterials.css";

export function ExternalMaterials({ sessionId, disabled }: { sessionId: string; disabled: boolean }) {
  const [items, setItems] = useState<Material[]>([]);
  const [url, setUrl] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [config, setConfig] = useState<SpeechConfig | null>(null);
  const path = `/api/sessions/${encodeURIComponent(sessionId)}/materials`;
  const cloudReady = Boolean(config?.endpoint && config.model && config.has_api_key);
  useEffect(() => {
    let active = true;
    if (sessionId && !disabled) {
      void api<{ items: Material[] }>(path).then((result) => { if (active) { setItems(result.items); setError(""); } }).catch((error: Error) => { if (active) setError(error.message); });
      void api<SpeechConfig>("/api/materials/transcription-settings").then((result) => { if (active) setConfig(result); }).catch((error: Error) => { if (active) setError(error.message); });
    }
    return () => { active = false; };
  }, [path, sessionId, disabled]);
  async function action(operation: () => Promise<unknown>) {
    setBusy(true); setError("");
    try {
      await operation();
      setItems((await api<{ items: Material[] }>(path)).items);
      return true;
    } catch (error) { setError((error as Error).message); return false; }
    finally { setBusy(false); }
  }
  async function toggle(item: Material, enabled: boolean) {
    const previous = items;
    setItems(items.map((entry) => entry.id === item.id ? { ...entry, enabled } : entry));
    const saved = await action(() => api(`${path}/${item.id}`, { method: "PATCH", body: JSON.stringify({ enabled }) }));
    if (!saved) setItems(previous);
  }
  async function addLink(event: FormEvent) {
    event.preventDefault();
    await action(async () => { await api(path, { method: "POST", body: JSON.stringify({ url: url.trim() }) }); setUrl(""); });
  }
  async function upload(file: File) {
    const isText = /\.(txt|md|srt|vtt)$/i.test(file.name);
    if (!isText && !cloudReady) { setError("请先展开云端转写设置，配置语音服务后再上传媒体。"); return; }
    if (file.size > (isText ? 1 : 24) * 1024 * 1024) { setError(`文件超过 ${isText ? 1 : 24} MB 上限。`); return; }
    await action(() => api(`${path}/upload?filename=${encodeURIComponent(file.name)}&source_id=${encodeURIComponent(sourceId)}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file }));
  }
  if (!sessionId) return null;
  return <details className="external-materials">
    <summary><span>外部材料</span><small>{items.length ? `${items.filter((item) => item.enabled).length} 份用于当前对话` : "一起读文章、字幕和文字稿"}</small></summary>
    <div className="materials-body">
      <p>提交链接后读取公开正文或字幕，并加入当前会话。资料卡会保留来源与实际取得的内容。</p>
      <form className="material-link-form" onSubmit={(event) => void addLink(event)}>
        <label className="field"><span>公开链接</span><input type="url" required value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://…" disabled={busy || disabled} /></label>
        <button className="primary-button" type="submit" disabled={busy || disabled || !url.trim()}>读取并加入对话</button>
      </form>
      <div className="material-upload-row">
        <label className="field"><span>补充到哪份资料</span><select value={sourceId} onChange={(event) => setSourceId(event.target.value)} disabled={busy || disabled}><option value="">作为独立材料</option>{items.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
        <label className="field"><span>补充字幕、文字稿或媒体</span><input type="file" accept=".txt,.md,.vtt,.srt,.mp3,.mp4,.m4a,.wav,.webm,.ogg,.flac,.mpeg,.mpga" disabled={busy || disabled} onChange={(event) => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; if (file) void upload(file); }} /></label>
      </div>
      <small>文字和字幕最大 1 MB；媒体最大 24 MB，选择后通过已配置的云端服务转写音轨。上传媒体仅保存转写结果。</small>
      {config && <TranscriptionSettings key={config.endpoint} config={config} onChange={setConfig} disabled={busy || disabled} />}
      {busy && <p role="status">正在读取或转写材料，请稍候…</p>}
      {error && <p role="alert" className="material-warning">{error}</p>}
      <div className="material-cards">{items.map((item) => <MaterialCard key={item.id} item={item} busy={busy || disabled} cloudReady={cloudReady}
        onToggle={(enabled) => void toggle(item, enabled)}
        onDelete={() => { if (window.confirm("删除这份资料卡？已发送的对话和模型记录不会撤回。")) void action(async () => { await api(`${path}/${item.id}`, { method: "DELETE" }); if (sourceId === item.id) setSourceId(""); }); }}
        onTranscribe={() => void action(() => api(`${path}/${item.id}/transcribe`, { method: "POST" }))} />)}</div>
      {items.length > 0 && <p className="material-footnote">勾选的原文会随后续消息发送。停用后不再附加；已发送的消息、回复和摘要仍保留。长材料会明确显示本轮节选范围，可上传较短片段继续讨论。</p>}
    </div>
  </details>;
}

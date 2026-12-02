export type Material = {
  id: string; title: string; source_url: string; content_source: string; fetched_at: string;
  content: string; content_type: string; coverage: string; error: string; status: string;
  enabled: boolean; context_chars: number; content_chars: number; media_url: string;
};

const kinds: Record<string, string> = { page_text: "页面文字", public_captions: "公开字幕", page_metadata: "仅页面信息", user_transcript: "补充文字稿", cloud_transcript: "云端音轨转写", unavailable: "读取失败" };

function Source({ url }: { url: string }) {
  return /^https?:\/\//i.test(url)
    ? <a href={url} target="_blank" rel="noreferrer">{url}</a>
    : <span>{url.startsWith("upload:") ? `上传文件：${decodeURIComponent(url.slice(7))}` : url}</span>;
}

export function MaterialCard({ item, busy, cloudReady, onToggle, onDelete, onTranscribe }: {
  item: Material; busy: boolean; cloudReady: boolean;
  onToggle: (enabled: boolean) => void; onDelete: () => void; onTranscribe: () => void;
}) {
  return <article className={`material-card ${item.status === "failed" ? "material-failed" : ""}`} aria-label={item.title}>
    <div className="material-card-heading"><strong>{item.title}</strong><span>{kinds[item.content_type] || item.content_type}</span></div>
    <div className="material-source"><Source url={item.source_url} /></div>
    {item.content_source !== item.source_url && <div className="material-source">文本来源：<Source url={item.content_source} /></div>}
    <small>读取于 {new Date(item.fetched_at).toLocaleString("zh-CN", { hour12: false })}</small>
    <p className="material-coverage">{item.coverage}</p>
    {item.error && <p className="material-warning">{item.error}</p>}
    {item.content && <details className="material-preview"><summary>查看已取得内容</summary><pre>{item.content}</pre></details>}
    <div className="material-card-actions">
      <label><input type="checkbox" checked={item.enabled} disabled={busy || item.status === "failed"} onChange={(event) => onToggle(event.target.checked)} />用于当前对话</label>
      <small>{item.enabled ? `本轮前 ${item.context_chars} / 共 ${item.content_chars} 字` : "不再附加原文"}</small>
      {item.media_url && <button type="button" disabled={busy || !cloudReady} onClick={onTranscribe}>云端转写音轨</button>}
      <button type="button" disabled={busy} onClick={onDelete}>删除资料卡</button>
    </div>
  </article>;
}

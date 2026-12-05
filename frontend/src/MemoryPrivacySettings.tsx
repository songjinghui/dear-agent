import type { Settings } from "./types";

type Props = {
  draft: Settings;
  onChange: (patch: Partial<Settings>) => void;
};

export function MemoryPrivacySettings({ draft, onChange }: Props) {
  const toggle = (label: string, description: string, key: "use_vector_memory_search") => (
    <div className="privacy-setting">
      <div><strong>{label}</strong><p>{description}</p></div>
      <button type="button" role="switch" aria-label={label} aria-checked={draft[key]} className={`toggle ${draft[key] ? "on" : ""}`} onClick={() => onChange({ [key]: !draft[key] } as Partial<Settings>)}><span /></button>
    </div>
  );

  return <>
    {toggle("启用本机向量语义检索", "使用本机 Ollama 嵌入模型查找同义表达，并在记忆页合并同主题下语义相近的偏好或经历；向量生成和索引均在本机进行。", "use_vector_memory_search")}
    <div className="privacy-setting"><div><strong>允许使用相关敏感记忆</strong><p>默认关闭。开启并保存后，向当前所选模型附加与话题相关的敏感记忆，不再逐次询问；可随时关闭。更换模型服务或模型后需重新开启并保存。严格私密记忆不参与检索注入。</p><small>关闭不撤回已经发送的内容，也不删除当前对话。</small></div>
      <button type="button" role="switch" aria-label="允许使用相关敏感记忆" aria-checked={!!draft.allow_sensitive_memories} disabled={!draft.use_memories_in_cloud} className={`toggle ${draft.allow_sensitive_memories ? "on" : ""}`} onClick={() => onChange({ allow_sensitive_memories: !draft.allow_sensitive_memories })}><span /></button>
    </div>
    {draft.use_vector_memory_search && <div className="form-grid memory-embedding-fields">
      <label className="field full-field"><span>本机 Ollama 嵌入地址</span><input value={draft.memory_embedding_url} onChange={(event) => onChange({ memory_embedding_url: event.target.value })} /><small>只接受 localhost / 127.0.0.1 的 /api/embed 地址。</small></label>
      <label className="field full-field"><span>嵌入模型名称</span><input value={draft.memory_embedding_model} onChange={(event) => onChange({ memory_embedding_model: event.target.value })} placeholder="例如 embeddinggemma" /><small>需在本机 Ollama 中安装此模型。服务不可用时会回退到关键词检索。</small></label>
    </div>}
  </>;
}

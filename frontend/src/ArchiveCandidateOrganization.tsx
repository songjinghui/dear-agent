import { useEffect, useState } from "react";
import { evidenceLabels } from "./constants";
import { invalidateSensitivityReview, isSensitivityReviewCurrent, sensitivityReviewFingerprint } from "./candidateSensitivityReview";
import { ArchiveSourcePreview } from "./ArchiveSourcePreview";
import type { ArchiveAnalysis, MemoryCandidate, MemorySensitivity } from "./types";

type CandidateReviewHandlers = {
  edits: Record<string, string>;
  onEdit: (id: string, content: string) => void;
  onMemoryType: (id: string, memoryType: MemoryCandidate["memory_type"]) => void;
  onSensitivity: (id: string, sensitivity: MemorySensitivity) => void;
  onDecision: (candidate: MemoryCandidate, action: "approve" | "reject") => void;
};

type CandidateReviewProps = CandidateReviewHandlers & { candidate: MemoryCandidate };

type Props = CandidateReviewHandlers & {
  analysis: ArchiveAnalysis;
};

function CandidateReviewCard(props: CandidateReviewProps) {
  const [reviewedFingerprint, setReviewedFingerprint] = useState<string | null>(null);
  const { candidate, edits, onEdit, onMemoryType, onSensitivity, onDecision } = props;
  const currentContent = edits[candidate.id] ?? candidate.content;
  const currentFingerprint = sensitivityReviewFingerprint(currentContent, candidate.sensitivity);

  useEffect(() => {
    setReviewedFingerprint(invalidateSensitivityReview());
  }, [candidate.content, candidate.sensitivity]);

  return <article className={`memory-candidate ${candidate.status}`}>
    <div className="candidate-top"><strong>{candidate.memory_type === "semantic" ? "稳定信息 / 看法" : candidate.memory_type === "working" ? "阶段性事项" : "经历"}</strong><span>{evidenceLabels[candidate.evidence_type] || "待判断"} · 重要度 {candidate.importance}/5{candidate.sensitivity === "private" ? " · 严格私密" : candidate.sensitivity === "sensitive" ? " · 敏感" : ""}</span></div>
    {candidate.status === "pending" ? <textarea aria-label="候选记忆内容" value={currentContent} onChange={(event) => { setReviewedFingerprint(invalidateSensitivityReview()); onEdit(candidate.id, event.target.value); }} rows={2} /> : <p>{currentContent}</p>}
    <small>{candidate.rationale}</small>
    <div className="candidate-citations">依据：{candidate.source_refs.length ? candidate.source_refs.map((reference) => <ArchiveSourcePreview key={`${reference.archive_id}-${reference.session_id}-${reference.message_id}`} reference={reference} label={`《${reference.session_title || "历史会话"}》#${reference.sequence} · ${reference.timestamp}`} />) : <span>无可验证来源</span>}</div>
    {candidate.status === "pending" ? <div className="candidate-actions">
      <label>记忆性质<select aria-label="记忆性质" value={candidate.memory_type} onChange={(event) => onMemoryType(candidate.id, event.target.value as MemoryCandidate["memory_type"])}><option value="episodic">重要经历</option><option value="semantic">稳定信息 / 看法</option><option value="working">阶段性事项</option></select></label>
      <label>敏感级别<select aria-label="敏感级别" value={candidate.sensitivity} onChange={(event) => { setReviewedFingerprint(invalidateSensitivityReview()); onSensitivity(candidate.id, event.target.value as MemorySensitivity); }}><option value="normal">普通</option><option value="sensitive">敏感（按设置授权）</option><option value="private">严格私密（永不发送）</option></select></label>
      <label><input type="checkbox" checked={isSensitivityReviewCurrent(reviewedFingerprint, currentFingerprint)} onChange={(event) => setReviewedFingerprint(event.target.checked ? currentFingerprint : null)} />我已核对本条敏感级别</label>
      <button onClick={() => onDecision(candidate, "reject")}>忽略</button><button className="primary-button" disabled={!isSensitivityReviewCurrent(reviewedFingerprint, currentFingerprint)} onClick={() => onDecision(candidate, "approve")}>逐条采纳</button>
    </div> : <div className="candidate-status">{candidate.status === "approved" ? "已写入长期记忆" : candidate.status === "superseded" ? "已归入主题记忆" : "已忽略"}</div>}
  </article>;
}

export function ArchiveCandidateOrganization({ analysis, ...reviewProps }: Props) {
  const organization = analysis.organization;

  return <section className="candidate-organization">
    {organization?.status === "queued" || organization?.status === "processing" ? <p className="analysis-progress-note">正在比较候选之间的人物和主题关系…</p> : null}
    {organization?.status === "waiting_retry" && <p className="analysis-progress-note">{organization.error} {organization.retry_after ? `预计 ${new Date(organization.retry_after).toLocaleString("zh-CN", { hour12: false })} 自动继续。` : "额度恢复后会自动继续。"}</p>}
    {organization?.error && <p className="analysis-error">{organization.error}</p>}
    {organization?.status === "complete" ? <>
      <div className="archive-list-heading">候选主题归类 <span>仅用于浏览；采纳和忽略均逐条进行</span></div>
      {organization.groups.map((group) => {
        const groupCandidates = group.candidate_ids
          .map((id) => analysis.candidates.find((candidate) => candidate.id === id))
          .filter((candidate): candidate is MemoryCandidate => !!candidate);
        return <section className="candidate-topic-group" key={group.id}>
          <h4>{group.topic}</h4>
          {groupCandidates.map((candidate) => <CandidateReviewCard key={candidate.id} {...reviewProps} candidate={candidate} />)}
        </section>;
      })}
    </> : analysis.candidates.length > 0 ? <OriginalCandidates candidates={analysis.candidates} {...reviewProps} /> : null}
  </section>;
}

export function OriginalCandidates({ candidates, ...reviewProps }: CandidateReviewHandlers & { candidates: MemoryCandidate[] }) {
  const topics = new Map<string, MemoryCandidate[]>();
  for (const candidate of candidates) {
    const topic = candidate.topic?.trim() || "其他主题";
    topics.set(topic, [...(topics.get(topic) ?? []), candidate]);
  }
  return <div className="candidate-list"><div className="archive-list-heading">原始记忆候选 <span>{candidates.filter((item) => item.status === "pending").length} 条待审核</span></div>
    {[...topics.entries()].map(([topic, entries]) => <section className="candidate-topic-group" key={topic}>
      <h4>{topic}</h4>
      {entries.map((candidate) => <CandidateReviewCard key={candidate.id} {...reviewProps} candidate={candidate} />)}
    </section>)}
  </div>;
}

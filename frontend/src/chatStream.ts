import type { MemorySuggestion, Message } from "./types";

type CompletedTurn = { user_message: Message; assistant_message: Message; memory_suggestions?: MemorySuggestion[] };
type StreamEvent = Partial<CompletedTurn> & { type: string; content?: string; message?: string };

export async function consumeChatStream(response: Response, callbacks: {
  onDelta: (content: string) => void;
  onDone: (turn: CompletedTurn) => void;
}) {
  if (!response.body) throw new Error("浏览器没有收到 Codex 响应流。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", complete = false;
  const applyBlock = (block: string) => {
    const line = block.split("\n").find((part) => part.startsWith("data: "));
    if (!line) return;
    const item = JSON.parse(line.slice(6)) as StreamEvent;
    if (item.type === "delta" && item.content) callbacks.onDelta(item.content);
    else if (item.type === "done" && item.user_message && item.assistant_message) {
      complete = true;
      callbacks.onDone(item as CompletedTurn);
    } else if (item.type === "error") throw new Error(item.message || "Codex 处理消息失败。");
    else if (item.type === "interrupted") throw new DOMException("已停止当前回复。", "AbortError");
  };
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      applyBlock(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
  if (buffer.trim()) applyBlock(buffer);
  if (!complete) throw new Error("Codex 响应流提前结束了。");
}

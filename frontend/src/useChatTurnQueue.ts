import { useCallback, useRef, useState } from "react";

export type QueuedChatTurn = {
  id: string;
  sessionId: string;
  content: string;
  readLinks: boolean;
};

type RunTurn = (turn: QueuedChatTurn, signal: AbortSignal) => Promise<void>;
type InterruptTurn = (sessionId: string) => Promise<void>;

export function useChatTurnQueue(runTurn: RunTurn, interruptTurn: InterruptTurn) {
  const runTurnRef = useRef(runTurn);
  const interruptTurnRef = useRef(interruptTurn);
  const pendingRef = useRef<QueuedChatTurn[]>([]);
  const drainingRef = useRef(false);
  const activeRef = useRef<QueuedChatTurn | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const interruptionRef = useRef<Promise<void> | null>(null);
  const [queuedMessages, setQueuedMessages] = useState<QueuedChatTurn[]>([]);
  const [activeTurn, setActiveTurn] = useState<QueuedChatTurn | null>(null);

  runTurnRef.current = runTurn;
  interruptTurnRef.current = interruptTurn;

  const drain = useCallback(async () => {
    if (drainingRef.current) return;
    drainingRef.current = true;
    try {
      while (pendingRef.current.length) {
        const next = pendingRef.current.shift()!;
        setQueuedMessages([...pendingRef.current]);
        const controller = new AbortController();
        activeRef.current = next;
        controllerRef.current = controller;
        setActiveTurn(next);
        try {
          await runTurnRef.current(next, controller.signal);
        } finally {
          const interruption = interruptionRef.current;
          if (interruption) await interruption.catch(() => undefined);
          if (interruptionRef.current === interruption) interruptionRef.current = null;
          activeRef.current = null;
          controllerRef.current = null;
          setActiveTurn(null);
        }
      }
    } finally {
      drainingRef.current = false;
    }
  }, []);

  const enqueue = useCallback((turn: QueuedChatTurn) => {
    pendingRef.current.push(turn);
    setQueuedMessages([...pendingRef.current]);
    void drain();
  }, [drain]);

  const interruptActive = useCallback(async () => {
    const active = activeRef.current;
    const controller = controllerRef.current;
    if (!active) return false;
    if (!interruptionRef.current) interruptionRef.current = interruptTurnRef.current(active.sessionId);
    try {
      await interruptionRef.current;
      return true;
    } finally {
      controller?.abort();
    }
  }, []);

  return { activeTurn, queuedMessages, enqueue, interruptActive };
}

import { useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { api } from "./api";
import type { MemoryTopic, Page } from "./types";

export function useMemoryTopics(page: Page, setError: Dispatch<SetStateAction<string>>) {
  const [topics, setTopics] = useState<MemoryTopic[]>([]);
  useEffect(() => {
    if (page === "memories") {
      void api<MemoryTopic[]>("/api/memory-topics").then(setTopics).catch((error) => setError(error.message));
    }
  }, [page, setError]);
  return topics;
}

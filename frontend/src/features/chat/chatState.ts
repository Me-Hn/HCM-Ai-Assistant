import type {
  ChatExport,
  ChatExportOffer,
  ChatHistoryMessage,
  ChatSource,
} from "../../lib/types";

export type Message = {
  id: string;
  role: "user" | "assistant" | "error";
  content: string;
  sources?: ChatSource[];
  export?: ChatExport;
  offer?: ChatExportOffer;
  question?: string;
  status?: number;
};

export function readMessages(key: string): Message[] {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(key) || "[]");
    return Array.isArray(value)
      ? value.filter(
          (item): item is Message =>
            item &&
            typeof item === "object" &&
            typeof item.id === "string" &&
            typeof item.content === "string" &&
            ["user", "assistant", "error"].includes(item.role),
        )
      : [];
  } catch {
    return [];
  }
}

export function historyFor(
  messages: Message[],
  retryQuestion?: string,
): ChatHistoryMessage[] {
  const prior =
    retryQuestion && messages[messages.length - 1]?.role === "error"
      ? messages.slice(0, -2)
      : messages;
  return prior
    .filter(
      (message): message is Message & { role: "user" | "assistant" } =>
        message.role === "user" || message.role === "assistant",
    )
    .slice(-4)
    .map((message) => ({
      role: message.role,
      content: message.content.slice(0, 500),
    }));
}

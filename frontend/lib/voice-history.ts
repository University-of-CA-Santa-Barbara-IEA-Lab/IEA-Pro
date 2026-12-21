import type { RealtimeItem } from "@openai/agents/realtime";

export function replayableHistory(history: RealtimeItem[]): RealtimeItem[] {
  return history.flatMap((item): RealtimeItem[] => {
      if (item.type === "message") {
        const text = item.content.map(part => "text" in part ? part.text : "transcript" in part ? part.transcript : "").filter(Boolean).join("\n");
        if (!text) return [];
        return [{ type: "message", itemId: item.itemId, role: item.role, ...(item.role === "system" ? {} : { status: "completed" as const }), content: [{ type: item.role === "assistant" ? "output_text" : "input_text", text }] } as RealtimeItem];
      }
      return [{ type: "message", itemId: item.itemId, role: "user", status: "completed", content: [{ type: "input_text", text: `Historical tool record (context only; do not execute again): ${JSON.stringify(item)}` }] }];
    });
}

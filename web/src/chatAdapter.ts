// Connects assistant-ui's LocalRuntime to our backend.
//
// LocalRuntime calls `run` once per user message. We POST the message to /chat, read the
// Server-Sent Events it streams back (see app/chat/events.py), and after every event
// yield the assistant message's content so far. Text arrives as text parts; tool activity
// and charts arrive as "tool-call" parts, which Thread.tsx renders by tool name.

import type { ChatModelAdapter } from "@assistant-ui/react";

type ToolResult = {
  status: "running" | "done" | "error";
  label: string;
  detail?: string | null;
  chart?: ChartEvent;
};

export type ChartEvent = {
  id: string;
  title: string;
  spec: Record<string, unknown>;
  columns: { field: string; title: string; format?: string }[];
  request: Record<string, unknown>;
};

type Part =
  | { type: "text"; text: string }
  | {
      type: "tool-call";
      toolCallId: string;
      toolName: string;
      args: Record<string, never>;
      argsText: string;
      result?: ToolResult;
    };

type ServerEvent =
  | { event: "conversation"; data: { id: string } }
  | { event: "text"; data: { delta: string } }
  | { event: "tool"; data: { id: string; name: string; status: ToolResult["status"]; label: string; detail?: string | null } }
  | { event: "chart"; data: ChartEvent }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: Record<string, never> };

// Open the app with ?debug to log every event from /chat in the browser console.
const DEBUG = new URLSearchParams(window.location.search).has("debug");

/** Remembers the Foundry conversation id between messages; reset it to start a new chat. */
export type Session = { conversationId?: string };

export function createChatAdapter(session: Session): ChatModelAdapter {
  return {
    async *run({ messages, abortSignal }) {
      const last = messages[messages.length - 1];
      const message = last.content.flatMap((p) => (p.type === "text" ? [p.text] : [])).join("\n");

      // Show "Thinking…" straight away: the first event can take a second or two to arrive.
      yield { content: withThinking([]) };

      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, conversation_id: session.conversationId ?? null }),
        signal: abortSignal,
      });
      if (!response.ok || !response.body) {
        const detail = await response.text().catch(() => "");
        throw new Error(`The chat service returned ${response.status}. ${detail}`);
      }

      let parts: Part[] = [];
      let finished = false;
      for await (const ev of readEvents(response.body)) {
        if (DEBUG) console.log(`[chat] ${ev.event}`, ev.data);
        parts = apply(parts, ev, session);
        finished ||= ev.event === "done";
        yield { content: finished ? parts : withThinking(parts) };
      }
      // A tool whose "done" never arrived (e.g. the stream was cut) should not spin forever.
      yield { content: settle(parts) };
    },
  };
}

function apply(parts: Part[], ev: ServerEvent, session: Session): Part[] {
  switch (ev.event) {
    case "conversation":
      session.conversationId = ev.data.id;
      return parts;
    case "text": {
      const last = parts[parts.length - 1];
      if (last?.type === "text") return [...parts.slice(0, -1), { ...last, text: last.text + ev.data.delta }];
      return [...parts, { type: "text", text: ev.data.delta }];
    }
    case "tool": {
      const { id, name, status, label, detail } = ev.data;
      const index = parts.findIndex((p) => p.type === "tool-call" && p.toolCallId === id);
      if (index === -1) return [...parts, toolPart(id, name, { status, label, detail })];
      return parts.map((p, i) =>
        i === index && p.type === "tool-call" ? { ...p, result: { ...p.result!, status, label, detail: detail ?? p.result?.detail } } : p,
      );
    }
    case "chart": {
      // Attach the chart to the show_chart call that is drawing it, so they render as one.
      const index = findLastIndex(parts, (p) => p.type === "tool-call" && p.toolName === "show_chart" && p.result?.status === "running");
      if (index === -1) return [...parts, toolPart(`chart-${ev.data.id}`, "show_chart", { status: "done", label: "Chart", chart: ev.data })];
      return parts.map((p, i) => (i === index && p.type === "tool-call" ? { ...p, result: { ...p.result!, chart: ev.data } } : p));
    }
    case "error":
      return [...parts, toolPart(`error-${parts.length}`, "notice", { status: "error", label: ev.data.message })];
    case "done":
      return parts;
  }
}

/**
 * Adds a "Thinking…" line while the agent is working but nothing on screen shows it: before
 * the first event, and after a tool finishes until the next text or tool starts. It is never
 * kept in the final message.
 */
function withThinking(parts: Part[]): Part[] {
  const last = parts[parts.length - 1];
  const busy = last?.type === "text" || (last?.type === "tool-call" && last.result?.status === "running");
  return busy ? parts : [...parts, toolPart("thinking", "thinking", { status: "running", label: "Thinking…" })];
}

function toolPart(id: string, name: string, result: ToolResult): Part {
  return { type: "tool-call", toolCallId: id, toolName: name, args: {}, argsText: "{}", result };
}

function settle(parts: Part[]): Part[] {
  return parts.map((p) =>
    p.type === "tool-call" && p.result?.status === "running" ? { ...p, result: { ...p.result, status: "done" } } : p,
  );
}

function findLastIndex<T>(items: T[], predicate: (item: T) => boolean): number {
  for (let i = items.length - 1; i >= 0; i--) if (predicate(items[i])) return i;
  return -1;
}

/** Parses a text/event-stream body. EventSource can't POST, so we read the stream ourselves. */
async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<ServerEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) yield { event, data: JSON.parse(data) } as ServerEvent;
    }
  }
}

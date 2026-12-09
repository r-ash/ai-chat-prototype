import {
  AuiIf,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  type ToolCallMessagePartComponent,
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import remarkGfm from "remark-gfm";
import { Chart } from "./Chart";
import type { ChartEvent } from "./chatAdapter";

const SUGGESTIONS = [
  "Where is the treatment gap largest in Malawi?",
  "How has ART coverage changed for men and women in Malawi?",
  "Show HIV prevalence by region in Malawi",
];

export function Thread() {
  return (
    <ThreadPrimitive.Root className="thread">
      <ThreadPrimitive.Viewport className="viewport">
        <AuiIf condition={(s) => s.thread.isEmpty}>
          <Welcome />
        </AuiIf>
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
      </ThreadPrimitive.Viewport>
      <Composer />
    </ThreadPrimitive.Root>
  );
}

function Welcome() {
  return (
    <div className="welcome">
      <h1>Ask about HIV estimates</h1>
      <p>Answers come only from modelled Naomi, Spectrum and SHIPP estimates, with charts where they help.</p>
      <div className="suggestions">
        {SUGGESTIONS.map((prompt) => (
          <ThreadPrimitive.Suggestion key={prompt} prompt={prompt} send className="suggestion">
            {prompt}
          </ThreadPrimitive.Suggestion>
        ))}
      </div>
    </div>
  );
}

function Composer() {
  return (
    <ComposerPrimitive.Root className="composer">
      <ComposerPrimitive.Input className="composer-input" placeholder="Ask about HIV estimates…" rows={1} autoFocus />
      <AuiIf condition={(s) => !s.thread.isRunning}>
        <ComposerPrimitive.Send className="composer-button">Send</ComposerPrimitive.Send>
      </AuiIf>
      <AuiIf condition={(s) => s.thread.isRunning}>
        <ComposerPrimitive.Cancel className="composer-button secondary">Stop</ComposerPrimitive.Cancel>
      </AuiIf>
    </ComposerPrimitive.Root>
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="message user">
      <div className="bubble">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="message assistant">
      <MessagePrimitive.Parts
        components={{
          Text: MarkdownText,
          tools: { by_name: { show_chart: ChartTool, notice: Notice, thinking: Thinking }, Fallback: ToolStatusLine },
        }}
      />
      <MessagePrimitive.Error>
        <p className="notice">Something went wrong reaching the chat service.</p>
      </MessagePrimitive.Error>
    </MessagePrimitive.Root>
  );
}

function MarkdownText() {
  return <MarkdownTextPrimitive remarkPlugins={[remarkGfm]} className="markdown" />;
}

type ToolResult = { status: "running" | "done" | "error"; label: string; detail?: string | null; chart?: ChartEvent };

const ToolStatusLine: ToolCallMessagePartComponent = (props) => {
  const result = props.result as ToolResult | undefined;
  if (!result) return null;
  const icon = result.status === "running" ? <span className="spinner" aria-hidden /> : result.status === "error" ? "⚠" : "✓";
  return (
    <div className={`tool-status ${result.status}`} role="status">
      <span className="tool-icon">{icon}</span>
      <span>{result.label}</span>
      {/* The tool's arguments are noise to users; only an error's reason is worth showing. */}
      {result.status === "error" && result.detail ? <span className="tool-detail">{result.detail}</span> : null}
    </div>
  );
};

const ChartTool: ToolCallMessagePartComponent = (props) => {
  const chart = (props.result as ToolResult | undefined)?.chart;
  if (chart) return <Chart chart={chart} />;
  return <ToolStatusLine {...props} />;
};

const Notice: ToolCallMessagePartComponent = (props) => (
  <p className="notice" role="alert">
    {(props.result as ToolResult | undefined)?.label}
  </p>
);

const Thinking: ToolCallMessagePartComponent = () => (
  <div className="tool-status thinking" role="status" aria-live="polite">
    <span className="tool-icon">
      <span className="spinner" aria-hidden />
    </span>
    <span className="thinking-label">Thinking…</span>
  </div>
);

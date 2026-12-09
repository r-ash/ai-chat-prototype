import { AssistantRuntimeProvider, useLocalRuntime } from "@assistant-ui/react";
import { useEffect, useMemo, useState } from "react";
import { createChatAdapter, type Session } from "./chatAdapter";
import { Thread } from "./Thread";

type ChatInfo = { agent: "demo" | "foundry"; agent_name: string | null };

export function App() {
  // A page reload starts a new conversation: there is no chat history yet.
  const session = useMemo<Session>(() => ({}), []);
  const adapter = useMemo(() => createChatAdapter(session), [session]);
  const runtime = useLocalRuntime(adapter);
  const info = useChatInfo();

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="app">
        <header className="header">
          <span className="brand">HIV Estimates Assistant</span>
          {info?.agent === "demo" ? <span className="badge">Offline demo – no AI</span> : null}
          {info?.agent === "foundry" ? <span className="badge subtle">Prototype · {info.agent_name}</span> : null}
          <button type="button" className="link-button" onClick={() => window.location.reload()}>
            New chat
          </button>
        </header>
        <Thread />
      </div>
    </AssistantRuntimeProvider>
  );
}

function useChatInfo(): ChatInfo | null {
  const [info, setInfo] = useState<ChatInfo | null>(null);
  useEffect(() => {
    fetch("/chat/info")
      .then((r) => (r.ok ? r.json() : null))
      .then(setInfo)
      .catch(() => setInfo(null));
  }, []);
  return info;
}

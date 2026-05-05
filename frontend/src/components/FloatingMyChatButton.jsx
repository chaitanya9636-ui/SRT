import React, { useEffect, useState, useCallback, useRef } from "react";
import "../styles/mychat.css";

const API = "http://localhost:8009/api";
const WS_URL = "ws://localhost:8009/ws/chat";
const POLL_INTERVAL = 30000;      // 30s polling (backup only)
const WS_RECONNECT_DELAY = 3000;  // 3s reconnect on drop

export default function FloatingMyChatButton() {
  const [totalUnread, setTotalUnread] = useState(0);
  const email = localStorage.getItem("email");

  const wsRef = useRef(null);
  const reconnectTimer = useRef(null);
  const pollTimer = useRef(null);

  // =====================================================
  // ✅ FETCH ACCURATE COUNT FROM DB (Single source of truth)
  // =====================================================
  const fetchUnread = useCallback(async () => {
    if (!email) return;
    try {
      const res = await fetch(`${API}/chat/unread-counts?viewer_email=${email}`);
      const data = await res.json();
      const total = Object.values(data).reduce((a, b) => a + b, 0);
      setTotalUnread(total);
    } catch {
      // silently fail
    }
  }, [email]);

  // =====================================================
  // ✅ WEBSOCKET WITH AUTO-RECONNECT
  // =====================================================
  const connectWebSocket = useCallback(() => {
    if (!email) return;

    // Close existing connection if any
    if (wsRef.current) {
      wsRef.current.onclose = null; // prevent reconnect loop on manual close
      wsRef.current.close();
    }

    const ws = new WebSocket(`${WS_URL}?email=${email}`);
    wsRef.current = ws;

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        // Re-fetch accurate count from DB on new message
        // (avoids wrong count from local +1 increment)
        if (data.type === "new_message") {
          fetchUnread();
        }
      } catch {
        // ignore parse errors
      }
    };

    ws.onclose = () => {
      // Auto-reconnect after delay
      reconnectTimer.current = setTimeout(() => {
        connectWebSocket();
      }, WS_RECONNECT_DELAY);
    };

    ws.onerror = () => {
      ws.close(); // triggers onclose → reconnect
    };
  }, [email, fetchUnread]);

  // =====================================================
  // ✅ MOUNT: fetch once, start WebSocket, start poll
  // =====================================================
  useEffect(() => {
    if (!email) return;

    fetchUnread();         // immediate fetch on mount
    connectWebSocket();    // WebSocket for real-time

    // Polling as backup (in case WebSocket drops for long time)
    pollTimer.current = setInterval(fetchUnread, POLL_INTERVAL);

    return () => {
      // Cleanup on unmount
      clearInterval(pollTimer.current);
      clearTimeout(reconnectTimer.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
      }
    };
  }, [email, fetchUnread, connectWebSocket]);

  const openMyChat = () => {
    window.location.href = "/mychat";
  };

  return (
    <div className="mychat-floating-wrapper" onClick={openMyChat}>
      💬
      {totalUnread > 0 && (
        <span className="floating-unread-badge">
          {totalUnread > 99 ? "99+" : totalUnread}
        </span>
      )}
    </div>
  );
}
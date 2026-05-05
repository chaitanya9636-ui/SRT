// import React, {
//   useEffect,
//   useRef,
//   useState,
//   useCallback
// } from "react";
// import "../styles/mychat.css";

// const API = "http://localhost:8009/api";

// export default function MyChatPopup({ close }) {

//   const email = localStorage.getItem("email");

//   const [receiverEmail, setReceiverEmail] = useState("");
//   const [chatGuid, setChatGuid] = useState(null);
//   const [messages, setMessages] = useState([]);
//   const [text, setText] = useState("");

//   const [chatList, setChatList] = useState([]);
//   const [unread, setUnread] = useState({});
//   const [chatPartner, setChatPartner] = useState("");

//   const [typingUser, setTypingUser] = useState(null);

//   const wsRef = useRef(null);
//   const chatEndRef = useRef(null);

//   const scrollToBottom = () => {
//     chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
//   };

//   useEffect(() => {
//     scrollToBottom();
//   }, [messages]);

//   // =============================
//   // LOAD CHAT LIST
//   // =============================
//   const loadChatList = useCallback(async () => {
//     try {
//       const res = await fetch(`${API}/chat/list?viewer_email=${email}`);
//       const data = await res.json();
//       setChatList(data || []);
//     } catch (err) {
//       console.log("Chat list load failed", err);
//     }
//   }, [email]);


//   // =============================
//   // WEBSOCKET
//   // =============================
//   useEffect(() => {
//     if (!email) return;

//     const ws = new WebSocket(`ws://localhost:8009/ws/chat?email=${email}`);
//     wsRef.current = ws;

//     ws.onopen = () => console.log("WS Connected Popup 👍");
//     ws.onclose = () => console.log("WS Closed Popup ❌");

//     ws.onmessage = (event) => {
//       const data = JSON.parse(event.data);

//       // typing
//       if (data.type === "typing") {
//         if (data.chat_guid === chatGuid && data.sender !== email) {
//           setTypingUser(data.sender);
//           setTimeout(() => setTypingUser(null), 2000);
//         }
//         return;
//       }

//       // SAME CHAT
//       if (data.chat_guid === chatGuid) {

//         // avoid duplicate sender msg
//         if (data.sender_email === email) return;

//         setMessages((prev) => [
//           ...prev,
//           {
//             sender_email: data.sender_email,
//             message_text: data.message,
//             delivered_at: true,
//             seen_at: true
//           },
//         ]);
//       }

//       // OTHER CHAT → increase unread
//       else {
//         setUnread((prev) => ({
//           ...prev,
//           [data.chat_guid]: (prev[data.chat_guid] || 0) + 1,
//         }));
//       }

//       loadChatList();
//     };

//     return () => ws.close();
//   }, [chatGuid, email, loadChatList]);


//   // =============================
//   // START CHAT
//   // =============================
//   const startChat = async () => {
//     if (!receiverEmail.trim()) return alert("Enter email");

//     const res = await fetch(
//       `${API}/chat/direct?sender_email=${email}&receiver_email=${receiverEmail}`,
//       { method: "POST" }
//     );

//     const data = await res.json();
//     if (!res.ok) return alert(data.detail || "Chat not allowed");

//     openChat(data.chat_guid);
//     loadChatList();
//   };


//   // =============================
//   // OPEN CHAT
//   // =============================
//   const openChat = async (guid) => {
//     try {
//       setChatGuid(guid);

//       const chat = chatList.find((c) => c.chat_guid === guid);
//       if (chat) setChatPartner(chat.participant_name || chat.participant_email);

//       setUnread((prev) => ({ ...prev, [guid]: 0 }));

//       const res = await fetch(`${API}/chat/${guid}/messages?viewer_email=${email}`);
//       const data = await res.json();

//       setMessages(
//         data.map((m) => ({
//           ...m,
//           delivered_at: !!m.delivered_at,
//           seen_at: !!m.seen_at
//         }))
//       );

//       // mark seen
//       await fetch(`${API}/chat/${guid}/seen?viewer_email=${email}`, {
//         method: "PATCH"
//       });

//     } catch (err) {
//       console.log("Open chat failed", err);
//       alert("Failed to fetch — backend offline?");
//     }
//   };


//   // =============================
//   // SEND MESSAGE
//   // =============================
//   const sendMessage = async () => {
//     if (!text.trim() || !chatGuid) return;

//     const msg = text;
//     setText("");

//     await fetch(
//       `${API}/chat/${chatGuid}/send?sender_email=${email}`,
//       {
//         method: "POST",
//         headers: { "Content-Type": "application/json" },
//         body: JSON.stringify(msg),
//       }
//     );

//     // instant UI update
//     setMessages((prev) => [
//       ...prev,
//       {
//         sender_email: email,
//         message_text: msg,
//         delivered_at: true,
//         seen_at: false
//       },
//     ]);

//     loadChatList();
//   };


//   // =============================
//   // TYPING
//   // =============================
//   const sendTyping = () => {
//     if (
//       !wsRef.current ||
//       wsRef.current.readyState !== WebSocket.OPEN ||
//       !chatGuid
//     )
//       return;

//     wsRef.current.send(
//       JSON.stringify({
//         type: "typing",
//         chat_guid: chatGuid,
//         sender: email,
//       })
//     );
//   };


//   // FIRST LOAD
//   useEffect(() => {
//     loadChatList();
//   }, [loadChatList]);


//   return (
//     <div className="chat-popup">

//       <button className="close-btn" onClick={close}>
//         ✖ Close
//       </button>

//       {/* LEFT PANEL */}
//       <div className="chat-left">
//         <h3>Chats</h3>

//         <div className="chat-search">
//           <input
//             value={receiverEmail}
//             onChange={(e) => setReceiverEmail(e.target.value)}
//             placeholder="Enter email"
//           />
//           <button onClick={startChat}>+</button>
//         </div>

//         <div className="chat-list">
//           {chatList.map((c, i) => (
//             <div
//               key={i}
//               className={`chat-item ${c.chat_guid === chatGuid ? "active" : ""}`}
//               onClick={() => openChat(c.chat_guid)}
//             >
//               <span>{c.participant_name || c.participant_email}</span>

//               {unread[c.chat_guid] > 0 && (
//                 <span className="unread-badge">{unread[c.chat_guid]}</span>
//               )}
//             </div>
//           ))}
//         </div>
//       </div>

//       {/* RIGHT PANEL */}
//       <div className="chat-right">
//         <h2>{chatPartner || "Chat 💬"}</h2>

//         {typingUser && <p className="typing">{typingUser} is typing...</p>}

//         <div className="chat-box">
//           {messages.map((m, i) => (
//             <div
//               key={i}
//               className={`msg ${m.sender_email === email ? "you" : "them"}`}
//             >
//               <small>{m.sender_email === email ? "You" : m.sender_email}</small>

//               <div>{m.message_text}</div>

//               {m.sender_email === email && (
//                 <small>
//                   {m.seen_at
//                     ? "✔✔ Seen"
//                     : m.delivered_at
//                       ? "✔ Delivered"
//                       : "Sent"}
//                 </small>
//               )}
//             </div>
//           ))}

//           <div ref={chatEndRef}></div>
//         </div>

//         {chatGuid && (
//           <div className="chat-input">
//             <input
//               value={text}
//               onChange={(e) => {
//                 setText(e.target.value);
//                 sendTyping();
//               }}
//               onKeyDown={(e) => e.key === "Enter" && sendMessage()}
//               placeholder="Type message…"
//             />

//             <button onClick={sendMessage}>Send</button>
//           </div>
//         )}
//       </div>
//     </div>
//   );
// }



import React, {
  useEffect,
  useRef,
  useState,
  useCallback
} from "react";
import "../styles/mychat.css";

const API = "http://localhost:8009/api";

export default function MyChatPopup({ close }) {

  const email = localStorage.getItem("email");

  const [receiverEmail, setReceiverEmail] = useState("");
  const [chatGuid, setChatGuid] = useState(null);
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");

  const [chatList, setChatList] = useState([]);
  const [unread, setUnread] = useState({});
  const [chatPartner, setChatPartner] = useState("");

  const [typingUser, setTypingUser] = useState(null);
  const [notification, setNotification] = useState(null); // { name, message }

  const wsRef = useRef(null);
  const chatEndRef = useRef(null);
  const chatGuidRef = useRef(null); // always up-to-date chatGuid for WS handler

  // keep ref in sync
  useEffect(() => {
    chatGuidRef.current = chatGuid;
  }, [chatGuid]);

  const scrollToBottom = () => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  // =============================
  // LOAD CHAT LIST
  // =============================
  const loadChatList = useCallback(async () => {
    try {
      const res = await fetch(`${API}/chat/list?viewer_email=${email}`);
      const data = await res.json();
      setChatList(data || []);
    } catch (err) {
      console.log("Chat list load failed", err);
    }
  }, [email]);

  // =============================
  // FETCH UNREAD COUNTS FROM SERVER
  // =============================
  const fetchUnreadCounts = useCallback(async () => {
    try {
      const res = await fetch(`${API}/chat/unread-counts?viewer_email=${email}`);
      const data = await res.json();
      setUnread(data || {});
    } catch (err) {
      console.log("Unread fetch failed", err);
    }
  }, [email]);

  // =============================
  // SHOW TOAST NOTIFICATION
  // =============================
  const showNotification = (senderEmail, message, chatList) => {
    const chat = chatList.find(c => c.participant_email === senderEmail);
    const name = chat?.participant_name || senderEmail;
    setNotification({ name, message });
    setTimeout(() => setNotification(null), 4000);
  };

  // =============================
  // WEBSOCKET
  // =============================
  useEffect(() => {
    if (!email) return;

    const ws = new WebSocket(`ws://localhost:8009/ws/chat?email=${email}`);
    wsRef.current = ws;

    ws.onopen = () => console.log("WS Connected Popup 👍");
    ws.onclose = () => console.log("WS Closed Popup ❌");

    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);

      // typing indicator
      if (data.type === "typing") {
        if (data.chat_guid === chatGuidRef.current && data.sender !== email) {
          setTypingUser(data.sender);
          setTimeout(() => setTypingUser(null), 2000);
        }
        return;
      }

      // new message event
      if (data.type === "new_message") {

        // SAME CHAT — append to messages
        if (data.chat_guid === chatGuidRef.current) {
          if (data.sender_email === email) return; // skip own echo

          setMessages((prev) => [
            ...prev,
            {
              sender_email: data.sender_email,
              message_text: data.message,
              delivered_at: true,
              seen_at: true
            },
          ]);

        } else {
          // DIFFERENT CHAT — increment unread badge
          if (data.is_unread) {
            setUnread((prev) => ({
              ...prev,
              [data.chat_guid]: (prev[data.chat_guid] || 0) + 1,
            }));

            // Show WhatsApp-style toast notification
            setChatList((currentList) => {
              showNotification(data.sender_email, data.message, currentList);
              return currentList;
            });
          }
        }

        loadChatList();
        return;
      }

      // Legacy fallback (no type field) — treat as new_message
      if (data.chat_guid) {
        if (data.chat_guid === chatGuidRef.current) {
          if (data.sender_email === email) return;
          setMessages((prev) => [
            ...prev,
            {
              sender_email: data.sender_email,
              message_text: data.message,
              delivered_at: true,
              seen_at: true
            },
          ]);
        } else {
          setUnread((prev) => ({
            ...prev,
            [data.chat_guid]: (prev[data.chat_guid] || 0) + 1,
          }));
        }
        loadChatList();
      }
    };

    return () => ws.close();
  }, [email, loadChatList]);


  // =============================
  // START CHAT
  // =============================
  const startChat = async () => {
    if (!receiverEmail.trim()) return alert("Enter email");

    const res = await fetch(
      `${API}/chat/direct?sender_email=${email}&receiver_email=${receiverEmail}`,
      { method: "POST" }
    );

    const data = await res.json();
    if (!res.ok) return alert(data.detail || "Chat not allowed");

    openChat(data.chat_guid);
    loadChatList();
  };


  // =============================
  // OPEN CHAT
  // =============================
  const openChat = async (guid) => {
    try {
      setChatGuid(guid);

      const chat = chatList.find((c) => c.chat_guid === guid);
      if (chat) setChatPartner(chat.participant_name || chat.participant_email);

      // Clear unread for this chat
      setUnread((prev) => ({ ...prev, [guid]: 0 }));

      const res = await fetch(`${API}/chat/${guid}/messages?viewer_email=${email}`);
      const data = await res.json();

      setMessages(
        data.map((m) => ({
          ...m,
          delivered_at: !!m.delivered_at,
          seen_at: !!m.seen_at
        }))
      );

      // mark seen in DB
      await fetch(`${API}/chat/${guid}/seen?viewer_email=${email}`, {
        method: "PATCH"
      });

    } catch (err) {
      console.log("Open chat failed", err);
      alert("Failed to fetch — backend offline?");
    }
  };


  // =============================
  // SEND MESSAGE
  // =============================
  const sendMessage = async () => {
    if (!text.trim() || !chatGuid) return;

    const msg = text;
    setText("");

    await fetch(
      `${API}/chat/${chatGuid}/send?sender_email=${email}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(msg),
      }
    );

    // instant UI update
    setMessages((prev) => [
      ...prev,
      {
        sender_email: email,
        message_text: msg,
        delivered_at: true,
        seen_at: false
      },
    ]);

    loadChatList();
  };


  // =============================
  // TYPING
  // =============================
  const sendTyping = () => {
    if (
      !wsRef.current ||
      wsRef.current.readyState !== WebSocket.OPEN ||
      !chatGuid
    )
      return;

    wsRef.current.send(
      JSON.stringify({
        type: "typing",
        chat_guid: chatGuid,
        sender: email,
      })
    );
  };


  // FIRST LOAD — fetch chats + unread counts from server
  useEffect(() => {
    loadChatList();
    fetchUnreadCounts();
  }, [loadChatList, fetchUnreadCounts]);


  // Total unread across ALL chats (for future use / floating button)
  const totalUnread = Object.values(unread).reduce((a, b) => a + b, 0);


  return (
    <div className="chat-popup">

      <button className="close-btn" onClick={close}>
        ✖ Close
      </button>

      {/* ===== WHATSAPP-STYLE TOAST NOTIFICATION ===== */}
      {notification && (
        <div className="chat-notification">
          <div style={{ fontSize: "20px" }}>💬</div>
          <div className="notification-content">
            <div className="notification-title">{notification.name}</div>
            <div className="notification-message">
              {notification.message.length > 50
                ? notification.message.slice(0, 50) + "…"
                : notification.message}
            </div>
          </div>
          <button
            className="notification-close"
            onClick={() => setNotification(null)}
          >
            ✕
          </button>
        </div>
      )}

      {/* LEFT PANEL */}
      <div className="chat-left">
        <h3>
          Chats
          {totalUnread > 0 && (
            <span className="unread-badge" style={{ marginLeft: "8px" }}>
              {totalUnread}
            </span>
          )}
        </h3>

        <div className="chat-search">
          <input
            value={receiverEmail}
            onChange={(e) => setReceiverEmail(e.target.value)}
            placeholder="Type name or email..."
          />
          <button onClick={startChat}>+</button>
        </div>

        <div className="chat-list">
          {chatList.map((c, i) => (
            <div
              key={i}
              className={`chat-item ${c.chat_guid === chatGuid ? "active" : ""} ${unread[c.chat_guid] > 0 ? "has-unread" : ""}`}
              onClick={() => openChat(c.chat_guid)}
            >
              <span className="chat-item-name">
                {c.participant_name || c.participant_email}
              </span>

              {unread[c.chat_guid] > 0 && (
                <span className="unread-badge">{unread[c.chat_guid]}</span>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* RIGHT PANEL */}
      <div className="chat-right">
        <h2>{chatPartner || "Chat 💬"}</h2>

        {typingUser && <p className="typing">{typingUser} is typing...</p>}

        <div className="chat-box">
          {messages.map((m, i) => (
            <div
              key={i}
              className={`msg ${m.sender_email === email ? "you" : "them"}`}
            >
              <small>{m.sender_email === email ? "You" : m.sender_email}</small>

              <div>{m.message_text}</div>

              {m.sender_email === email && (
                <small>
                  {m.seen_at
                    ? "✔✔ Seen"
                    : m.delivered_at
                      ? "✔ Delivered"
                      : "Sent"}
                </small>
              )}
            </div>
          ))}

          <div ref={chatEndRef}></div>
        </div>

        {chatGuid && (
          <div className="chat-input">
            <input
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                sendTyping();
              }}
              onKeyDown={(e) => e.key === "Enter" && sendMessage()}
              placeholder="Type message…"
            />

            <button onClick={sendMessage}>Send</button>
          </div>
        )}
      </div>
    </div>
  );
}

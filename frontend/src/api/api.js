export const API_BASE = "https://a6e9b3042705.ngrok-free.app"; 
// ⭐ ALWAYS UPDATE THIS WHEN NGROK URL CHANGES

export async function loginUser(username, password) {
  try {
    const response = await fetch(`${API_BASE}/api/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        username: username,
        password: password
      })
    });

    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || "Login failed");
    }

    return await response.json();

  } catch (error) {
    throw new Error("Server not reachable");
  }
}

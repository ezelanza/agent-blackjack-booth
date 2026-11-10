// Shared helpers for the booth pages.
const SUIT = { s: "♠", h: "♥", d: "♦", c: "♣" };

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function card(c) {
  const rank = c[0] === "T" ? "10" : c[0];
  const red = c[1] === "h" || c[1] === "d";
  return `<span class="card${red ? " red" : ""}">${rank}${SUIT[c[1]]}</span>`;
}

function cards(list) { return (list || []).map(card).join(""); }

function signed(n) { return (n > 0 ? "+" : "") + n; }

function connect(onMessage) {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = () => setTimeout(() => connect(onMessage), 1000);
}

const BASE_CSS = `
  body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0b3d2e; color: #f4f4f4; }
  .card { display: inline-block; min-width: 2.1em; padding: .2em .3em; margin: .08em; border-radius: .2em;
          background: #fff; color: #111; font-weight: 700; text-align: center; box-shadow: 0 2px 4px #0006; }
  .card.red { color: #c62828; }
  .pos { color: #7be38f; } .neg { color: #ff8a80; }
`;
document.head.insertAdjacentHTML("beforeend", `<style>${BASE_CSS}</style>`);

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

// Every page of the booth, for the home page (/) and the ☰ Menu on every other page.
const BOOTH_PAGES = [
  { title: "At the booth", pages: [
    { name: "Play", url: "/play", what: "The game, for the TV: Ace's call, the scoreboard, player names, and the agent platform" },
    { name: "Dealer", url: "/dealer", what: "The dealer's next step and any misread card" },
    { name: "Camera", url: "/camera", what: "What the overhead camera sees, with detections" },
    { name: "Report", url: "/report", what: "How many people played, how they did against Ace, and the agent's calls" },
  ] },
  { title: "Before the booth opens", pages: [
    { name: "Zones", url: "/setup", what: "Draw the dealer's and the seats' zones on the camera image" },
    { name: "Detection test", url: "/detect", what: "Check that cards and the turn marker are read" },
    { name: "Train", url: "/train", what: "Teach the models your deck and turn marker" },
  ] },
];

// A small ☰ Menu button in the bottom-right corner: open it to go to any page.
document.addEventListener("DOMContentLoaded", () => {
  if (location.pathname === "/") return;
  const style = document.createElement("style");
  style.textContent = `
    #booth-menu { position: fixed; right: 12px; text-align: right; bottom: 12px; z-index: 9999; font: 14px system-ui, -apple-system, sans-serif; }
    #booth-menu > button { background: #001e50cc; color: #fff; border: 1px solid #005193; border-radius: 2px;
                           padding: 6px 12px; cursor: pointer; opacity: .55; font: inherit; }
    #booth-menu > button:hover, #booth-menu.open > button { opacity: 1; border-color: #00c7fd; }
    #booth-menu nav { display: none; text-align: left; margin-bottom: 8px; background: #00255f; border: 1px solid #005193; padding: 6px 0; min-width: 210px;
                      box-shadow: 0 6px 20px #0008; }
    #booth-menu.open nav { display: block; }
    #booth-menu nav a { display: block; padding: 7px 16px; color: #fff; text-decoration: none; }
    #booth-menu nav a:hover { background: #002d6e; color: #00c7fd; }
    #booth-menu nav a.here { color: #00c7fd; }
    #booth-menu nav .group { padding: 8px 16px 4px; color: #8fa3c0; font-size: 12px; text-transform: uppercase; letter-spacing: .08em; }`;
  document.head.appendChild(style);
  const menu = document.createElement("div");
  menu.id = "booth-menu";
  menu.innerHTML = `<nav><a href="/">Home</a>${BOOTH_PAGES.map((g) => `<div class="group">${esc(g.title)}</div>` +
    g.pages.map((p) => `<a href="${p.url}"${p.url === location.pathname ? ' class="here"' : ""}>${esc(p.name)}</a>`).join("")).join("")}</nav>
    <button type="button">☰ Menu</button>`;
  menu.querySelector("button").onclick = (e) => { e.stopPropagation(); menu.classList.toggle("open"); };
  document.addEventListener("click", (e) => { if (!menu.contains(e.target)) menu.classList.remove("open"); });
  document.body.appendChild(menu);
});

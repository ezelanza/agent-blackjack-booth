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

// Big screens (a 4K TV, or a TV that says it is 1080p): zoom the page up so it reads from across the booth.
// fill: true (/play, /report): zoom until the content just fits one screen, and stretch the page to the bottom;
// it fits again on resize, and when a round makes the content taller.
// Otherwise (pages that scroll): zoom with the screen width, from 1 at 1440 px wide.
function fitScreen({ fill = false } = {}) {
  const root = document.documentElement;
  const overflows = () => root.scrollHeight > root.clientHeight + 1 || root.scrollWidth > root.clientWidth + 1;
  const fit = () => {
    const body = document.body;
    if (!fill) { root.style.zoom = Math.max(1, innerWidth / 1440); return; }
    root.style.zoom = 1; body.style.minHeight = "0px";
    let z = Math.max(1, Math.min(innerHeight / body.scrollHeight, innerWidth / 1150) * 0.97);
    root.style.zoom = z;
    while (z > 1 && overflows()) { z = Math.max(1, z * 0.96); root.style.zoom = z; }
    body.style.minHeight = `${Math.floor(innerHeight / z) - 1}px`;
  };
  if (document.readyState === "complete") fit(); else addEventListener("load", fit);
  addEventListener("resize", fit);
  if (fill) setInterval(() => { if (root.scrollHeight > root.clientHeight + 1) fit(); }, 3000);
}

// Every page of the booth, for the home page (/) and the ☰ Menu on every other page.
const BOOTH_PAGES = [
  { title: "At the booth", pages: [
    { name: "Play", url: "/play", what: "The game, for the TV: Ace's call, the scoreboard, player names, and the agent platform" },
    { name: "Camera", url: "/camera", what: "What the overhead camera sees, with detections" },
    { name: "Report", url: "/report", what: "How many people played, how they did against Ace, and the agent's calls" },
  ] },
  { title: "Before the booth opens", pages: [
    { name: "Set up the table", url: "/train", what: "Draw the zones, check that cards and the turn marker are read, and teach the models your deck and marker" },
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

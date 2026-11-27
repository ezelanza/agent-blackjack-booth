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

// Big screens (a 4K TV, or a TV that says it is 1080p): make the page big enough to read from across the booth.
// fill: true (/play, /report): scale the whole page so its content just fits one screen, and stretch it to the
// bottom. It is measured at the width it will have, so long lines that wrap are counted, and fitted again on
// resize and when a round makes the content taller. A scale (not zoom) keeps the measuring exact.
// Otherwise (pages that scroll): zoom with the screen width, from 1 at 1440 px wide.
function fitScreen({ fill = false } = {}) {
  const root = document.documentElement;
  let z = 1;
  const contentHeight = (scale) => {  // the page's natural height, laid out at the width it gets at this scale
    const body = document.body;
    body.style.width = `${innerWidth / scale}px`;
    body.style.minHeight = "0px";
    return body.scrollHeight;
  };
  const fit = () => {
    const body = document.body;
    if (!fill) { root.style.zoom = Math.max(1, innerWidth / 1440); return; }
    let lo = 1, hi = Math.max(1, innerWidth / 1150);
    if (contentHeight(1) > innerHeight) hi = 1;  // too tall even at normal size: leave it, the page scrolls
    for (let i = 0; i < 14 && hi - lo > 0.005; i++) {
      const mid = (lo + hi) / 2;
      if (contentHeight(mid) * mid <= innerHeight * 0.98) lo = mid; else hi = mid;
    }
    z = lo;
    contentHeight(z);
    body.style.transformOrigin = "0 0";
    body.style.transform = z > 1 ? `scale(${z})` : "";
    body.style.minHeight = `${Math.floor(innerHeight / z)}px`;
    root.style.overflow = z > 1 ? "hidden" : "";
  };
  if (document.readyState === "complete") fit(); else addEventListener("load", fit);
  addEventListener("resize", fit);
  if (fill) setInterval(() => {  // the content grew past the screen, or shrank a lot: fit again
    const body = document.body;
    body.style.minHeight = "0px";
    const natural = body.scrollHeight;
    body.style.minHeight = `${Math.floor(innerHeight / z)}px`;
    if (natural * z > innerHeight + 1 || (z < innerWidth / 1150 && natural * z < innerHeight * 0.85)) fit();
  }, 3000);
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

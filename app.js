const summaryCards = document.getElementById("summary-cards");
const interfaceGrid = document.getElementById("interface-grid");
const projectNotes = document.getElementById("project-notes");
const lastUpdated = document.getElementById("last-updated");
const canvas = document.getElementById("throughput-chart");
const ctx = canvas.getContext("2d");

function formatRate(value) {
  if (!Number.isFinite(value)) return "0 B/s";
  const units = ["B/s", "KB/s", "MB/s", "GB/s"];
  let size = value;
  let unit = units[0];
  for (const candidate of units) {
    unit = candidate;
    if (size < 1024 || candidate === units.at(-1)) break;
    size /= 1024;
  }
  return `${size.toFixed(size >= 100 ? 0 : size >= 10 ? 1 : 2)} ${unit}`;
}

function formatBandwidth(bitsPerSec) {
  if (!Number.isFinite(bitsPerSec) || bitsPerSec <= 0) return "Unavailable";
  const units = ["bps", "Kbps", "Mbps", "Gbps"];
  let size = bitsPerSec;
  let unit = units[0];
  for (const candidate of units) {
    unit = candidate;
    if (size < 1000 || candidate === units.at(-1)) break;
    size /= 1000;
  }
  return `${size.toFixed(size >= 100 ? 0 : size >= 10 ? 1 : 2)} ${unit}`;
}

function formatTime(isoTime) {
  const date = new Date(isoTime);
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function renderSummary(summary) {
  const cards = [
    {
      label: "Aggregate Throughput",
      value: formatRate(summary.aggregateTotalPerSec),
      caption: "Live receive + send across all interfaces",
    },
    {
      label: "Inbound Traffic",
      value: formatRate(summary.aggregateReceivedPerSec),
      caption: "Current downstream rate",
    },
    {
      label: "Outbound Traffic",
      value: formatRate(summary.aggregateSentPerSec),
      caption: "Current upstream rate",
    },
    {
      label: "Interfaces Active",
      value: `${summary.activeCount} / ${summary.interfaceCount}`,
      caption: `Peak observed: ${formatRate(summary.peakTotalPerSec)}`,
    },
  ];

  summaryCards.innerHTML = cards
    .map(
      (card) => `
        <article class="metric-card">
          <div class="metric-label">${card.label}</div>
          <div class="metric-value">${card.value}</div>
          <div class="metric-caption">${card.caption}</div>
        </article>
      `
    )
    .join("");
}

function renderNotes(notes) {
  projectNotes.innerHTML = notes
    .map((note) => `<div class="note-card">${note}</div>`)
    .join("");
}

function renderInterfaces(interfaces) {
  interfaceGrid.innerHTML = interfaces
    .map((item) => {
      const statusClass = item.state.toLowerCase().includes("connected")
        ? "status-connected"
        : "status-disconnected";
      const utilization = Math.max(2, Math.min(item.utilization || 0, 100));
      return `
        <article class="interface-card">
          <div class="interface-head">
            <div>
              <h3>${item.alias}</h3>
              <div class="interface-subtitle">${item.name}</div>
            </div>
            <div class="status-pill ${statusClass}">${item.state}</div>
          </div>
          <div class="throughput-row">
            <div class="throughput-stat">
              <div class="tiny">Receive</div>
              <strong>${formatRate(item.receivedPerSec)}</strong>
            </div>
            <div class="throughput-stat">
              <div class="tiny">Send</div>
              <strong>${formatRate(item.sentPerSec)}</strong>
            </div>
            <div class="throughput-stat">
              <div class="tiny">Packets/sec</div>
              <strong>${item.packetsPerSec.toFixed(1)}</strong>
            </div>
          </div>
          <div class="bar-row">
            <span class="tiny">Utilization</span>
            <span class="tiny">${item.utilization.toFixed(2)}%</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:${utilization}%"></div>
          </div>
          <div class="legend">
            <span>Link: ${formatBandwidth(item.currentBandwidth)}</span>
            <span>Total: ${formatRate(item.totalPerSec)}</span>
          </div>
          <div class="interface-meta" style="margin-top: 14px;">
            <span>IP: ${item.ipv4 || "Unavailable"}</span>
            <span>Gateway: ${item.gateway || "Unavailable"}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderChart(history) {
  const width = canvas.width;
  const height = canvas.height;
  ctx.clearRect(0, 0, width, height);

  ctx.fillStyle = "rgba(255,255,255,0.02)";
  ctx.fillRect(0, 0, width, height);

  const padding = { top: 24, right: 20, bottom: 28, left: 20 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(...history.map((point) => point.totalPerSec), 1);

  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i += 1) {
    const y = padding.top + (plotHeight / 4) * i;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
  }

  const drawSeries = (key, color) => {
    ctx.beginPath();
    history.forEach((point, index) => {
      const x = padding.left + (plotWidth * index) / Math.max(history.length - 1, 1);
      const y = padding.top + plotHeight - (point[key] / maxValue) * plotHeight;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    ctx.stroke();
  };

  drawSeries("receivedPerSec", "#39d0ff");
  drawSeries("sentPerSec", "#6effb4");
  drawSeries("totalPerSec", "#ffba49");

  ctx.fillStyle = "rgba(242, 247, 255, 0.8)";
  ctx.font = '14px "Bahnschrift"';
  ctx.fillText("Receive", padding.left, height - 8);
  ctx.fillText("Send", padding.left + 100, height - 8);
  ctx.fillText("Total", padding.left + 176, height - 8);
}

function render(payload) {
  renderSummary(payload.summary);
  renderNotes(payload.projectNotes);
  renderInterfaces(payload.interfaces);
  renderChart(payload.history);
  lastUpdated.textContent = `Streaming live data • ${formatTime(payload.generatedAt)}`;
}

async function bootstrap() {
  const snapshot = await fetch("/api/snapshot").then((response) => response.json());
  render(snapshot);

  const stream = new EventSource("/events");
  stream.onmessage = (event) => render(JSON.parse(event.data));
  stream.onerror = () => {
    lastUpdated.textContent = "Reconnecting to live stream...";
  };
}

bootstrap();
